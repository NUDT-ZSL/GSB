#include "court_parser.h"

#include <chrono>
#include <cerrno>
#include <charconv>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <exception>
#include <limits>
#include <iostream>
#include <string>
#include <vector>
#include <sys/stat.h>

using namespace courtstream;
using Clock = std::chrono::steady_clock;

namespace {

void appendUInt(std::string &out, u64 value) {
    char buffer[32];
    const auto result = std::to_chars(buffer, buffer + sizeof(buffer), value);
    out.append(buffer, result.ptr - buffer);
}

u64 nowNs() {
    return static_cast<u64>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            Clock::now().time_since_epoch())
            .count());
}

void appendFieldRecordJson(std::string &out, const FieldRecord &record) {
    out += "{\"schema\":\"court-field-record/v1\",";
    out += "\"object_index\":";
    appendUInt(out, record.object_index);
    out += ",\"field_index\":";
    appendUInt(out, record.field_index);
    out += ",\"path\":";
    appendJsonQuoted(out, record.path);
    out += ",\"value_type\":";
    appendJsonQuoted(out, record.value_type);
    out += ",\"lexical_type\":";
    appendJsonQuoted(out, record.lexical_type);
    out += ",\"value\":";
    out += record.value_json;
    out += ',';
    if (!record.partial_value_json.empty()) {
        out += "\"partial_value\":";
        out += record.partial_value_json;
        out += ',';
    }
    out += "\"raw_lexeme\":";
    appendJsonQuoted(out, record.raw_lexeme);
    out += ',';
    out += "\"has_key\":";
    out += record.has_key ? "true," : "false,";
    if (record.has_key) {
        out += "\"key_start_byte\":";
        appendUInt(out, record.key_start_byte);
        out += ",\"key_end_byte\":";
        appendUInt(out, record.key_end_byte);
        out += ',';
    } else {
        out += "\"key_start_byte\":null,\"key_end_byte\":null,";
    }
    out += "\"start_byte\":";
    appendUInt(out, record.start_byte);
    out += ",\"end_byte\":";
    appendUInt(out, record.end_byte);
    out += ",\"evidence_start_byte\":";
    appendUInt(out, record.evidence_start_byte);
    out += ",\"evidence_end_byte\":";
    appendUInt(out, record.evidence_end_byte);
    out += ",\"verdict\":";
    appendJsonQuotedCString(out, verdictName(record.verdict));
    out += ",\"reason_code\":";
    appendJsonQuoted(out, record.reason_code);
    out += ",\"reason\":";
    appendJsonQuoted(out, record.reason);
    out += '}';
}

std::string serializeFieldRecord(const FieldRecord &record) {
    std::string out;
    out.reserve(512 + record.path.size() + record.raw_lexeme.size() +
                record.partial_value_json.size());
    appendFieldRecordJson(out, record);
    return out;
}

std::string serializeAuditEntry(const AuditEntry &entry) {
    std::string out;
    out += "{\"schema\":\"court-audit-entry/v1\",";
    out += "\"seq\":" + std::to_string(entry.seq) + ",";
    out += "\"object_index\":" + std::to_string(entry.object_index) + ",";
    out += "\"field_index\":" + std::to_string(entry.field_index) + ",";
    out += "\"path\":" + quoteJson(entry.path) + ",";
    out += "\"value_type\":" + quoteJson(entry.value_type) + ",";
    out += "\"verdict\":" + quoteJson(entry.verdict) + ",";
    out += "\"reason_code\":" + quoteJson(entry.reason_code) + ",";
    out += "\"start_byte\":" + std::to_string(entry.start_byte) + ",";
    out += "\"end_byte\":" + std::to_string(entry.end_byte) + ",";
    out += "\"evidence_start_byte\":" +
           std::to_string(entry.evidence_start_byte) + ",";
    out += "\"evidence_end_byte\":" +
           std::to_string(entry.evidence_end_byte) + "}";
    return out;
}

std::string serializeResendItem(const ResendItem &item) {
    std::string out;
    out += "{\"schema\":\"court-resend-item/v1\",";
    out += "\"object_index\":" + std::to_string(item.object_index) + ",";
    out += "\"field_index\":" + std::to_string(item.field_index) + ",";
    out += "\"path\":" + quoteJson(item.path) + ",";
    out += "\"category\":" + quoteJson(item.category) + ",";
    out += "\"reason\":" + quoteJson(item.reason) + ",";
    out += "\"start_byte\":" + std::to_string(item.start_byte) + ",";
    out += "\"end_byte\":" + std::to_string(item.end_byte) + ",";
    out += "\"basis_start_byte\":" + std::to_string(item.basis_start_byte) + ",";
    out += "\"basis_end_byte\":" + std::to_string(item.basis_end_byte) + "}";
    return out;
}

u64 readPeakRssKib() {
    FILE *status = std::fopen("/proc/self/status", "r");
    if (!status) return 0;
    char line[512];
    u64 peak = 0;
    while (std::fgets(line, sizeof(line), status)) {
        if (std::strncmp(line, "VmHWM:", 6) == 0) {
            std::sscanf(line + 6, "%llu", reinterpret_cast<unsigned long long *>(&peak));
            break;
        }
    }
    std::fclose(status);
    return peak;
}

u64 countTopLevelObjects(FILE *input) {
    std::rewind(input);
    std::vector<u8> buffer(1 << 20);
    u64 count = 0;
    int depth = 0;
    bool in_string = false;
    bool escaped = false;

    size_t length = 0;
    while ((length = std::fread(buffer.data(), 1, buffer.size(), input)) > 0) {
        for (size_t i = 0; i < length; ++i) {
            const u8 byte = buffer[i];
            if (in_string) {
                if (escaped) {
                    escaped = false;
                } else if (byte == '\\') {
                    escaped = true;
                } else if (byte == '"') {
                    in_string = false;
                }
                continue;
            }
            if (byte == '"') {
                in_string = true;
            } else if (byte == '{') {
                if (depth == 0) ++count;
                ++depth;
            } else if (byte == '}' && depth > 0) {
                --depth;
            }
        }
    }
    std::rewind(input);
    return count;
}

class ReportSink : public RecordSink {
public:
    ReportSink(const std::string &fields_path, const std::string &audit_path,
               const std::string &resend_path,
               const std::string &rejections_path,
               u64 audit_per_1000, u64 resend_per_1000,
               u64 audit_capacity_override)
        : audit_path_(audit_path), resend_path_(resend_path),
          audit_per_1000_(audit_per_1000), resend_per_1000_(resend_per_1000),
          audit_capacity_override_(audit_capacity_override) {
        fields_ = std::fopen(fields_path.c_str(), "wb");
        if (!fields_) {
            throw std::runtime_error("cannot open fields output: " + fields_path);
        }
        std::setvbuf(fields_, nullptr, _IOFBF, 1 << 20);
        if (!rejections_path.empty()) {
            rejections_ = std::fopen(rejections_path.c_str(), "wb");
            if (!rejections_) {
                std::fclose(fields_);
                throw std::runtime_error("cannot open rejection output: " +
                                         rejections_path);
            }
            std::setvbuf(rejections_, nullptr, _IOFBF, 1 << 20);
        }
    }

    ~ReportSink() override {
        if (fields_) std::fclose(fields_);
        if (rejections_) std::fclose(rejections_);
    }

    void onObjectStarted(u64 object_index, u64) override {
        object_started_ = std::max(object_started_, object_index);
    }

    void onObjectCompleted(u64 object_index, u64, u64, u64) override {
        object_completed_ = std::max(object_completed_, object_index);
    }

    void onField(const FieldRecord &record) override {
        ++field_count_;
        line_buffer_.clear();
        appendFieldRecordJson(line_buffer_, record);
        line_buffer_.push_back('\n');
        std::fwrite(line_buffer_.data(), 1, line_buffer_.size(), fields_);

        if (record.verdict == Verdict::Rejected) {
            ++rejected_count_;
            if (rejections_) {
                std::fwrite(line_buffer_.data(), 1, line_buffer_.size(),
                            rejections_);
            }
        } else if (record.verdict == Verdict::ResendRequired) {
            ++resend_field_count_;
        }

        AuditEntry entry;
        entry.seq = ++audit_sequence_;
        entry.object_index = record.object_index;
        entry.field_index = record.field_index;
        entry.path = record.path;
        entry.value_type = record.value_type;
        entry.verdict = verdictName(record.verdict);
        entry.reason_code = record.reason_code;
        entry.start_byte = record.start_byte;
        entry.end_byte = record.end_byte;
        entry.evidence_start_byte = record.evidence_start_byte;
        entry.evidence_end_byte = record.evidence_end_byte;
        audit_.push_back(entry);

        const u64 capacity = auditCapacity(record.object_index);
        while (audit_.size() > capacity) {
            audit_.pop_front();
        }
    }

    void onResend(const ResendItem &item) override {
        if (resend_items_.size() < resend_capacity_) {
            resend_items_.push_back(item);
        }
    }

    void setMessageCount(u64 message_count) {
        message_count_ = message_count;
        resend_capacity_ =
            (message_count_ * resend_per_1000_ + 999) / 1000;
    }

    void finalize(u64 message_count) {
        const u64 resend_capacity =
            (message_count * resend_per_1000_ + 999) / 1000;
        if (resend_items_.size() > resend_capacity) {
            resend_items_.resize(static_cast<size_t>(resend_capacity));
        }

        if (!resend_path_.empty()) {
            FILE *out = std::fopen(resend_path_.c_str(), "wb");
            if (!out) throw std::runtime_error("cannot open resend output");
            for (const ResendItem &item : resend_items_) {
                const std::string line = serializeResendItem(item);
                std::fwrite(line.data(), 1, line.size(), out);
                std::fputc('\n', out);
            }
            std::fclose(out);
        }

        if (!audit_path_.empty()) {
            FILE *out = std::fopen(audit_path_.c_str(), "wb");
            if (!out) throw std::runtime_error("cannot open audit output");
            for (const AuditEntry &entry : audit_) {
                const std::string line = serializeAuditEntry(entry);
                std::fwrite(line.data(), 1, line.size(), out);
                std::fputc('\n', out);
            }
            std::fclose(out);
        }
    }

    u64 field_count() const { return field_count_; }
    u64 rejected_count() const { return rejected_count_; }
    u64 resend_field_count() const { return resend_field_count_; }
    u64 object_started() const { return object_started_; }
    u64 object_completed() const { return object_completed_; }
    u64 audit_count() const { return audit_.size(); }
    u64 resend_count() const { return resend_items_.size(); }
    u64 audit_sequence() const { return audit_sequence_; }

private:
    u64 auditCapacity(u64 object_index) const {
        if (audit_capacity_override_ != 0) return audit_capacity_override_;
        if (message_count_ != 0) {
            return (message_count_ * audit_per_1000_ + 999) / 1000;
        }
        return (object_index * audit_per_1000_ + 999) / 1000;
    }

    FILE *fields_ = nullptr;
    FILE *rejections_ = nullptr;
    std::string audit_path_;
    std::string resend_path_;
    u64 audit_per_1000_;
    u64 resend_per_1000_;
    u64 audit_capacity_override_;

    u64 field_count_ = 0;
    u64 rejected_count_ = 0;
    u64 resend_field_count_ = 0;
    u64 object_started_ = 0;
    u64 object_completed_ = 0;
    u64 audit_sequence_ = 0;
    std::deque<AuditEntry> audit_;
    std::vector<ResendItem> resend_items_;
    std::string line_buffer_;
    u64 message_count_ = 0;
    u64 resend_capacity_ = std::numeric_limits<u64>::max();
};

struct Options {
    std::string command = "process";
    std::string input;
    std::string fields = "court-fields.jsonl";
    std::string audit = "court-audit.jsonl";
    std::string resend = "court-resend.jsonl";
    std::string rejections;
    std::string metrics;
    std::string mode = "fixed";
    u64 block_size = 65536;
    u64 audit_per_1000 = 50;
    u64 resend_per_1000 = 20;
    u64 audit_capacity = 0;
    u64 repeat = 1;
};

u64 parseU64(const std::string &value) {
    size_t used = 0;
    unsigned long long parsed = std::stoull(value, &used, 10);
    if (used != value.size()) throw std::runtime_error("invalid integer: " + value);
    return static_cast<u64>(parsed);
}

void printHelp() {
    std::cout <<
        "court-stream-processor - arbitrary-chunk JSON court transcript kernel\n\n"
        "Usage:\n"
        "  court-stream-processor process --input FILE [options]\n"
        "  court-stream-processor selftest\n"
        "  court-stream-processor audit-read --audit FILE [--object N] [--path P]\n\n"
        "Options:\n"
        "  --fields PATH          JSONL field records (default court-fields.jsonl)\n"
        "  --audit PATH           bounded audit ring JSONL (default court-audit.jsonl)\n"
        "  --resend PATH          resend list JSONL (default court-resend.jsonl)\n"
        "  --rejections PATH      optional all rejected field records\n"
        "  --metrics PATH         optional metrics JSON\n"
        "  --mode MODE            fixed|byte|escape_mid|utf8_mid|burst\n"
        "  --block-size N         fixed chunk size in bytes (default 65536)\n"
        "  --audit-per-1000 N     audit ring ratio (default 50)\n"
        "  --resend-per-1000 N    resend cap ratio (default 20)\n"
        "  --audit-capacity N     fixed audit ring capacity override\n"
        "  -h, --help             show this help\n";
}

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
            bool cut_here = false;
            if (escape_mode_) {
                cut_here = observeEscape(byte);
            } else if ((byte & 0x80u) != 0 &&
                       ((byte & 0xe0u) == 0xc0u || (byte & 0xf0u) == 0xe0u ||
                        (byte & 0xf8u) == 0xf0u)) {
                cut_here = true;
            }
            if (cut_here || chunk.size() >= max_chunk_) {
                return true;
            }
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
    std::vector<u8> chunk_;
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
        if ((chunk_index_ & 1u) == 0) {
            lcg_ = lcg_ * 1664525u + 1013904223u;
            desired = 1 + static_cast<u64>(lcg_ % 256u);
        } else {
            lcg_ = lcg_ * 1664525u + 1013904223u;
            desired = 262144 + static_cast<u64>(lcg_ % (1024u * 1024u - 262144 + 1));
        }
        ++chunk_index_;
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
    u64 chunk_index_ = 0;
    u32 lcg_ = 0x12345678u;
};

int writeMetrics(const Options &options, u64 input_bytes, u64 chunks,
                 u64 wall_ns, u64 feed_ns_sum, const LatencyHistogram &hist,
                 const ReportSink &sink, u64 peak_rss_kib,
                 u64 syntax_errors) {
    if (options.metrics.empty()) return 0;
    FILE *out = std::fopen(options.metrics.c_str(), "wb");
    if (!out) {
        std::cerr << "cannot open metrics output: " << options.metrics << '\n';
        return 2;
    }
    const double wall_seconds = static_cast<double>(wall_ns) / 1.0e9;
    const double feed_seconds = static_cast<double>(feed_ns_sum) / 1.0e9;
    std::fprintf(out, "{\n");
    std::fprintf(out, "  \"schema\": \"court-stream-metrics/v1\",\n");
    std::fprintf(out, "  \"input\": %s,\n", quoteJson(options.input).c_str());
    std::fprintf(out, "  \"mode\": %s,\n", quoteJson(options.mode).c_str());
    std::fprintf(out, "  \"block_size\": %llu,\n",
                 static_cast<unsigned long long>(options.block_size));
    std::fprintf(out, "  \"input_bytes\": %llu,\n",
                 static_cast<unsigned long long>(input_bytes));
    std::fprintf(out, "  \"chunks\": %llu,\n",
                 static_cast<unsigned long long>(chunks));
    std::fprintf(out, "  \"object_started\": %llu,\n",
                 static_cast<unsigned long long>(sink.object_started()));
    std::fprintf(out, "  \"object_completed\": %llu,\n",
                 static_cast<unsigned long long>(sink.object_completed()));
    std::fprintf(out, "  \"field_records\": %llu,\n",
                 static_cast<unsigned long long>(sink.field_count()));
    std::fprintf(out, "  \"rejected_records\": %llu,\n",
                 static_cast<unsigned long long>(sink.rejected_count()));
    std::fprintf(out, "  \"resend_field_records\": %llu,\n",
                 static_cast<unsigned long long>(sink.resend_field_count()));
    std::fprintf(out, "  \"resend_items_written\": %llu,\n",
                 static_cast<unsigned long long>(sink.resend_count()));
    std::fprintf(out, "  \"audit_entries_written\": %llu,\n",
                 static_cast<unsigned long long>(sink.audit_count()));
    std::fprintf(out, "  \"audit_sequence\": %llu,\n",
                 static_cast<unsigned long long>(sink.audit_sequence()));
    std::fprintf(out, "  \"syntax_errors\": %llu,\n",
                 static_cast<unsigned long long>(syntax_errors));
    std::fprintf(out, "  \"wall_ns\": %llu,\n",
                 static_cast<unsigned long long>(wall_ns));
    std::fprintf(out, "  \"feed_ns_sum\": %llu,\n",
                 static_cast<unsigned long long>(feed_ns_sum));
    std::fprintf(out, "  \"wall_throughput_mib_per_s\": %.6f,\n",
                 wall_seconds > 0 ? (input_bytes / 1048576.0) / wall_seconds : 0.0);
    std::fprintf(out, "  \"feed_throughput_mib_per_s\": %.6f,\n",
                 feed_seconds > 0 ? (input_bytes / 1048576.0) / feed_seconds : 0.0);
    std::fprintf(out, "  \"peak_rss_kib\": %llu,\n",
                 static_cast<unsigned long long>(peak_rss_kib));
    std::fprintf(out, "  \"latency\": {\n");
    std::fprintf(out, "    \"samples\": %llu,\n",
                 static_cast<unsigned long long>(hist.count()));
    std::fprintf(out, "    \"max_ns\": %llu,\n",
                 static_cast<unsigned long long>(hist.max_ns()));
    std::fprintf(out, "    \"p95_ns_upper\": %llu,\n",
                 static_cast<unsigned long long>(hist.percentileUpperNs(0.95)));
    std::fprintf(out, "    \"p99_ns_upper\": %llu\n",
                 static_cast<unsigned long long>(hist.percentileUpperNs(0.99)));
    std::fprintf(out, "  }\n");
    std::fprintf(out, "}\n");
    std::fclose(out);
    return 0;
}

int runProcess(const Options &options) {
    if (options.input.empty()) {
        std::cerr << "error: --input is required\n";
        printHelp();
        return 2;
    }
    FILE *input = std::fopen(options.input.c_str(), "rb");
    if (!input) {
        std::cerr << "error: cannot open input: " << options.input << ": "
                  << std::strerror(errno) << '\n';
        return 2;
    }

    ReportSink sink(options.fields, options.audit, options.resend,
                    options.rejections, options.audit_per_1000,
                    options.resend_per_1000, options.audit_capacity);
    sink.setMessageCount(countTopLevelObjects(input));
    StreamParser parser(sink);
    LatencyHistogram histogram;

    u64 input_bytes = 0;
    u64 chunks = 0;
    u64 feed_ns_sum = 0;
    const u64 wall_start = nowNs();

    auto timeFeed = [&](const u8 *data, size_t size) {
        const u64 start = nowNs();
        parser.feed(data, size);
        const u64 elapsed = nowNs() - start;
        histogram.record(elapsed);
        feed_ns_sum += elapsed;
        input_bytes += size;
        ++chunks;
    };

    if (options.mode == "fixed" || options.mode == "byte") {
        BufferedChunks reader(input, options.block_size, options.mode == "byte");
        const u8 *data = nullptr;
        size_t size = 0;
        while (reader.next(data, size)) {
            timeFeed(data, size);
        }
    } else if (options.mode == "escape_mid" || options.mode == "utf8_mid") {
        PlannedChunks reader(input, options.mode == "escape_mid");
        std::vector<u8> chunk;
        while (reader.next(chunk)) {
            timeFeed(chunk.data(), chunk.size());
        }
    } else if (options.mode == "burst") {
        BurstChunks reader(input);
        std::vector<u8> chunk;
        while (reader.next(chunk)) {
            timeFeed(chunk.data(), chunk.size());
        }
    } else {
        std::fclose(input);
        std::cerr << "error: unknown mode: " << options.mode << '\n';
        return 2;
    }

    parser.finish();
    sink.finalize(parser.object_count());
    const u64 wall_ns = nowNs() - wall_start;
    const u64 peak_rss = readPeakRssKib();
    std::fclose(input);

    const int metric_status = writeMetrics(
        options, input_bytes, chunks, wall_ns, feed_ns_sum, histogram, sink,
        peak_rss, parser.syntax_error_count());
    if (metric_status != 0) return metric_status;

    std::cout << "{\"status\":\"ok\",\"input_bytes\":" << input_bytes
              << ",\"chunks\":" << chunks
              << ",\"objects\":" << parser.object_count()
              << ",\"fields\":" << sink.field_count()
              << ",\"rejected\":" << sink.rejected_count()
              << ",\"resend\":" << sink.resend_count()
              << ",\"audit\":" << sink.audit_count()
              << ",\"peak_rss_kib\":" << peak_rss << "}\n";
    return parser.syntax_error_count() == 0 ? 0 : 3;
}

class CollectSink : public RecordSink {
public:
    std::vector<FieldRecord> fields;
    std::vector<ResendItem> resends;
    u64 started = 0;
    u64 completed = 0;

    void onObjectStarted(u64 index, u64) override { started = index; }
    void onObjectCompleted(u64 index, u64, u64, u64) override {
        completed = index;
    }
    void onField(const FieldRecord &record) override { fields.push_back(record); }
    void onResend(const ResendItem &item) override { resends.push_back(item); }
};

const FieldRecord *findField(const CollectSink &sink, const std::string &path) {
    for (const FieldRecord &record : sink.fields) {
        if (record.path == path) return &record;
    }
    return nullptr;
}

int runSelfTest() {
    const std::string sample =
        R"({"speaker":"张\\u4e09","unicode":"王","layer":"\\u56db",)"
        R"("actual_unicode":"\u9a6c","ts":1.7338e9,"ts_int":1733800000,)"
        R"("bad_exp":1E+,"lead":-007,"trail":123abc,"dot":1.,)"
        R"("empty":{},"nested":{"city":"北京"},"items":[1,2.5,"中",true,null,[]]}{})";

    CollectSink whole_sink;
    StreamParser whole_parser(whole_sink);
    whole_parser.feed(reinterpret_cast<const u8 *>(sample.data()), sample.size());
    whole_parser.finish();

    CollectSink byte_sink;
    StreamParser byte_parser(byte_sink);
    for (char ch : sample) {
        byte_parser.feed(reinterpret_cast<const u8 *>(&ch), 1);
    }
    byte_parser.finish();

    int failures = 0;
    auto check = [&](bool condition, const std::string &message) {
        if (!condition) {
            std::cerr << "selftest failure: " << message << '\n';
            ++failures;
        }
    };

    check(whole_sink.fields.size() == byte_sink.fields.size(),
          "whole/byte field count differs");
    check(whole_sink.resends.size() == byte_sink.resends.size(),
          "whole/byte resend count differs");
    for (size_t i = 0; i < std::min(whole_sink.fields.size(),
                                    byte_sink.fields.size()); ++i) {
        check(serializeFieldRecord(whole_sink.fields[i]) ==
                  serializeFieldRecord(byte_sink.fields[i]),
              "byte cut changed record " + std::to_string(i));
    }

    const FieldRecord *speaker = findField(whole_sink, "speaker");
    check(speaker && speaker->verdict == Verdict::Accepted &&
              speaker->value_json == quoteJson("张\\u4e09"),
          "multi-backslash Unicode layer decoded incorrectly");
    const FieldRecord *unicode = findField(whole_sink, "unicode");
    check(unicode && unicode->value_json == quoteJson("王"),
          "ordinary Unicode escape decoded incorrectly");
    const FieldRecord *actual = findField(whole_sink, "actual_unicode");
    check(actual && actual->value_json == quoteJson("马"),
          "unicode escape field incorrect");
    const FieldRecord *layer = findField(whole_sink, "layer");
    check(layer && layer->value_json == quoteJson("\\u56db"),
          "double-backslash layer decoded incorrectly");
    const FieldRecord *ts = findField(whole_sink, "ts");
    check(ts && ts->verdict == Verdict::Accepted && ts->value_json == "1.7338e9",
          "valid exponent number not accepted");
    const FieldRecord *bad_exp = findField(whole_sink, "bad_exp");
    check(bad_exp && bad_exp->verdict == Verdict::Rejected &&
              bad_exp->reason_code == "exponent_missing_digits" &&
              bad_exp->evidence_end_byte == bad_exp->end_byte,
          "missing exponent not rejected with interval");
    const FieldRecord *lead = findField(whole_sink, "lead");
    check(lead && lead->verdict == Verdict::Rejected &&
              lead->reason_code == "leading_zero",
          "leading zero not rejected");
    const FieldRecord *trail = findField(whole_sink, "trail");
    check(trail && trail->verdict == Verdict::Rejected &&
              trail->reason_code == "trailing_non_separator" &&
              trail->evidence_start_byte == trail->start_byte + 3,
          "trailing characters not located");
    const FieldRecord *empty = findField(whole_sink, "empty");
    check(empty && empty->verdict == Verdict::ResendRequired &&
              empty->reason_code == "empty_object",
          "nested empty object not listed for resend");
    const FieldRecord *root_empty = findField(whole_sink, "$");
    check(root_empty && root_empty->verdict == Verdict::ResendRequired,
          "top-level empty object not listed");
    const FieldRecord *city = findField(whole_sink, "nested.city");
    check(city && city->value_json == quoteJson("北京"),
          "nested UTF-8 field path/value incorrect");
    check(findField(whole_sink, "items[5]") != nullptr,
          "array empty object record missing");
    check(whole_sink.resends.size() >= 2, "expected empty-object resend items");

    if (failures == 0) {
        std::cout << "selftest ok: " << whole_sink.fields.size()
                  << " fields, " << whole_sink.resends.size()
                  << " resend items\n";
        return 0;
    }
    std::cerr << "selftest failed with " << failures << " failures\n";
    return 1;
}

int runAuditRead(const Options &options, const std::string &object_filter,
                 const std::string &path_filter) {
    FILE *input = std::fopen(options.audit.c_str(), "rb");
    if (!input) {
        std::cerr << "cannot open audit file: " << options.audit << '\n';
        return 2;
    }
    char line[1 << 20];
    u64 shown = 0;
    while (std::fgets(line, sizeof(line), input)) {
        std::string text = line;
        if (!object_filter.empty() &&
            text.find("\"object_index\":" + object_filter) == std::string::npos) {
            continue;
        }
        if (!path_filter.empty() &&
            text.find("\"path\":" + quoteJson(path_filter)) == std::string::npos) {
            continue;
        }
        std::fputs(line, stdout);
        ++shown;
    }
    std::fclose(input);
    std::cout << "{\"read_back_entries\":" << shown << "}\n";
    return 0;
}

} // namespace

int main(int argc, char **argv) {
    Options options;
    std::string audit_object_filter;
    std::string audit_path_filter;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto nextValue = [&](const std::string &name) -> std::string {
            if (i + 1 >= argc) throw std::runtime_error("missing value for " + name);
            return argv[++i];
        };
        try {
            if (arg == "-h" || arg == "--help") {
                printHelp();
                return 0;
            } else if (arg == "process") {
                options.command = "process";
            } else if (arg == "selftest") {
                return runSelfTest();
            } else if (arg == "bench") {
                options.command = "bench";
            } else if (arg == "audit-read") {
                options.command = "audit-read";
            } else if (arg == "--input") {
                options.input = nextValue(arg);
            } else if (arg == "--fields") {
                options.fields = nextValue(arg);
            } else if (arg == "--audit") {
                options.audit = nextValue(arg);
            } else if (arg == "--resend") {
                options.resend = nextValue(arg);
            } else if (arg == "--rejections") {
                options.rejections = nextValue(arg);
            } else if (arg == "--metrics") {
                options.metrics = nextValue(arg);
            } else if (arg == "--mode") {
                options.mode = nextValue(arg);
            } else if (arg == "--block-size") {
                options.block_size = parseU64(nextValue(arg));
            } else if (arg == "--audit-per-1000") {
                options.audit_per_1000 = parseU64(nextValue(arg));
            } else if (arg == "--resend-per-1000") {
                options.resend_per_1000 = parseU64(nextValue(arg));
            } else if (arg == "--audit-capacity") {
                options.audit_capacity = parseU64(nextValue(arg));
            } else if (arg == "--repeat") {
                options.repeat = parseU64(nextValue(arg));
            } else if (arg == "--object") {
                audit_object_filter = nextValue(arg);
            } else if (arg == "--path") {
                audit_path_filter = nextValue(arg);
            } else if (!arg.empty() && arg[0] == '-') {
                throw std::runtime_error("unknown option: " + arg);
            } else if (options.input.empty()) {
                options.input = arg;
            } else {
                throw std::runtime_error("unexpected positional argument: " + arg);
            }
        } catch (const std::exception &error) {
            std::cerr << "error: " << error.what() << '\n';
            return 2;
        }
    }

    try {
        if (options.command == "audit-read") {
            return runAuditRead(options, audit_object_filter, audit_path_filter);
        }
        return runProcess(options);
    } catch (const std::exception &error) {
        std::cerr << "fatal: " << error.what() << '\n';
        return 2;
    }
}
