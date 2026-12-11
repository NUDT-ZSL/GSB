#include "brm/json_writer.hpp"

#include <sstream>

#include "brm/xml_text.hpp"

namespace brm {

namespace {

void appendKey(std::string& out, const std::string& key) {
    out.push_back('"');
    out += key;
    out += "\":";
}

std::string attributeJson(const Attribute& attribute) {
    std::string out = "[";
    out += jsonQuote(attribute.name);
    out.push_back(',');
    out += jsonQuote(attribute.value);
    out.push_back(']');
    return out;
}

std::string diagnosticJson(const Diagnostic& diagnostic) {
    std::string out = "{";
    appendKey(out, "code"); out += jsonQuote(diagnostic.code); out.push_back(',');
    appendKey(out, "category"); out += jsonQuote(diagnostic.category); out.push_back(',');
    appendKey(out, "severity"); out += jsonQuote(diagnostic.severity); out.push_back(',');
    appendKey(out, "message"); out += jsonQuote(diagnostic.message); out.push_back(',');
    appendKey(out, "path"); out += jsonQuote(diagnostic.path); out.push_back(',');
    appendKey(out, "range"); out += rangeJson(diagnostic.range);
    out.push_back('}');
    return out;
}

std::string sourceJson(const SourceSegment& source) {
    std::string out = "{";
    appendKey(out, "kind"); out += jsonQuote(source.kind); out.push_back(',');
    appendKey(out, "text"); out += jsonQuote(source.text); out.push_back(',');
    appendKey(out, "range"); out += rangeJson(source.range); out.push_back(',');
    appendKey(out, "content_range"); out += rangeJson(source.range); out.push_back(',');
    appendKey(out, "token_range"); out += rangeJson(source.token_range); out.push_back(',');
    appendKey(out, "path"); out += jsonQuote(source.path); out.push_back(',');
    appendKey(out, "pending_id"); out += jsonQuote(source.pending_id);
    out += ",\"attributes\":[";
    for (std::size_t i = 0; i < source.attributes.size(); ++i) {
        if (i) out.push_back(',');
        out += attributeJson(source.attributes[i]);
    }
    out.push_back(']');
    out.push_back('}');
    return out;
}

} // namespace

std::string rangeJson(const ByteRange& range) {
    return "[" + std::to_string(range.begin) + "," +
           std::to_string(range.end) + "]";
}

std::string recordToJson(const RecordResult& record) {
    std::string out;
    out.reserve(record.merged_text.size() + 1024);
    out += "{\"type\":\"record\",\"schema\":\"brm-record/v1\",";
    appendKey(out, "ordinal"); out += std::to_string(record.ordinal); out.push_back(',');
    appendKey(out, "record_id"); out += jsonQuote(record.record_id); out.push_back(',');
    appendKey(out, "observation_point"); out += jsonQuote(record.observation_point); out.push_back(',');
    appendKey(out, "path"); out += jsonQuote(record.path); out.push_back(',');
    appendKey(out, "xpath"); out += jsonQuote(record.xpath); out.push_back(',');
    appendKey(out, "record_range"); out += rangeJson(record.record_range); out.push_back(',');
    appendKey(out, "description_range"); out += rangeJson(record.description_range); out.push_back(',');
    appendKey(out, "content_range"); out += rangeJson(record.content_range); out.push_back(',');
    appendKey(out, "merged_text"); out += jsonQuote(record.merged_text); out.push_back(',');
    appendKey(out, "source_sequence"); out += "[";
    for (std::size_t i = 0; i < record.source_sequence.size(); ++i) {
        if (i) out.push_back(',');
        out += jsonQuote(record.source_sequence[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "source_ranges"); out += "[";
    for (std::size_t i = 0; i < record.source_ranges.size(); ++i) {
        if (i) out.push_back(',');
        out += rangeJson(record.source_ranges[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "merge_source_sequence"); out += "[";
    for (std::size_t i = 0; i < record.merge_source_sequence.size(); ++i) {
        if (i) out.push_back(',');
        out += jsonQuote(record.merge_source_sequence[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "merge_source_ranges"); out += "[";
    for (std::size_t i = 0; i < record.merge_source_ranges.size(); ++i) {
        if (i) out.push_back(',');
        out += rangeJson(record.merge_source_ranges[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "sources"); out += "[";
    for (std::size_t i = 0; i < record.sources.size(); ++i) {
        if (i) out.push_back(',');
        out += sourceJson(record.sources[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "resolved_pending_ids"); out += "[";
    for (std::size_t i = 0; i < record.resolved_pending_ids.size(); ++i) {
        if (i) out.push_back(',');
        out += jsonQuote(record.resolved_pending_ids[i]);
    }
    out.push_back(']'); out.push_back(',');
    appendKey(out, "status"); out += jsonQuote(record.status); out.push_back(',');
    appendKey(out, "verdict"); out += jsonQuote(record.verdict); out.push_back(',');
    appendKey(out, "reason_code"); out += jsonQuote(record.reason_code); out.push_back(',');
    appendKey(out, "reason_category"); out += jsonQuote(record.reason_category); out.push_back(',');
    appendKey(out, "tail_truncated"); out += record.tail_truncated ? "true" : "false"; out.push_back(',');
    appendKey(out, "empty_description"); out += record.empty_description ? "true" : "false"; out.push_back(',');
    appendKey(out, "finalize_ns"); out += std::to_string(record.finalize_ns); out.push_back(',');
    appendKey(out, "diagnostics"); out += "[";
    for (std::size_t i = 0; i < record.diagnostics.size(); ++i) {
        if (i) out.push_back(',');
        out += diagnosticJson(record.diagnostics[i]);
    }
    out += "]}";
    return out;
}

std::string pendingSnapshotToJson(std::uint64_t chunk_index,
                                  std::uint64_t offset,
                                  const std::vector<PendingFragment>& pending) {
    std::string out = "{\"type\":\"pending_snapshot\",";
    appendKey(out, "chunk_index"); out += std::to_string(chunk_index); out.push_back(',');
    appendKey(out, "offset"); out += std::to_string(offset); out.push_back(',');
    appendKey(out, "pending"); out += "[";
    for (std::size_t i = 0; i < pending.size(); ++i) {
        const PendingFragment& fragment = pending[i];
        if (i) out.push_back(',');
        out += "{";
        appendKey(out, "id"); out += jsonQuote(fragment.id); out.push_back(',');
        appendKey(out, "kind"); out += jsonQuote(fragment.kind); out.push_back(',');
        appendKey(out, "range"); out += rangeJson(fragment.range); out.push_back(',');
        appendKey(out, "record_id"); out += jsonQuote(fragment.record_id); out.push_back(',');
        appendKey(out, "path"); out += jsonQuote(fragment.path); out.push_back(',');
        appendKey(out, "hex_prefix"); out += jsonQuote(fragment.hex_prefix); out.push_back(',');
        appendKey(out, "detail"); out += jsonQuote(fragment.detail);
        out.push_back('}');
    }
    out += "]}";
    return out;
}

std::string metricsToJson(const ParseMetrics& metrics, std::uint64_t input_bytes) {
    std::ostringstream out;
    out << "{\"type\":\"metrics\",\"input_bytes\":" << input_bytes
        << ",\"feed_bytes\":" << metrics.bytes
        << ",\"records_started\":" << metrics.records_started
        << ",\"results\":" << metrics.results
        << ",\"ready\":" << metrics.ready
        << ",\"resend\":" << metrics.resend
        << ",\"reject\":" << metrics.reject
        << ",\"incomplete\":" << metrics.incomplete
        << ",\"finalize_latencies_ns\":[";
    for (std::size_t i = 0; i < metrics.finalize_latencies_ns.size(); ++i) {
        if (i) out << ',';
        out << metrics.finalize_latencies_ns[i];
    }
    out << "]}";
    return out.str();
}

} // namespace brm
