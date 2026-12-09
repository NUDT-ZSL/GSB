#include "gsb/runner.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace gsb {
namespace {

constexpr std::array<std::string_view, 12> stations = {
    "青岛海洋观测站", "东海浮标站",   "南海观测站",   "黄海海洋站",
    "渤海观测站",     "舟山浮标站",   "厦门海洋站",   "北海观测站",
    "三亚浮标站",     "连云港海洋站", "大连观测站",   "海口浮标站",
};

constexpr std::array<std::string_view, 4> interfaces = {
    "WAVE-01", "TEMP-01", "LOC-01", "SAL-01",
};

constexpr std::array<std::string_view, 4> temperatures = {
    "12.5", "0", "-1.25", "-7.25e-1",
};

constexpr std::array<std::string_view, 4> waves = {
    "-2.5e-3", "120.315", "0", "1.2e+2",
};

constexpr std::array<std::string_view, 4> latitudes = {
    "36.024", "-1.25", "34.99", "0",
};

constexpr std::array<std::string_view, 4> longitudes = {
    "-7.25e-1", "0", "1.2e+2", "36.024",
};

class Rng {
public:
    explicit Rng(std::uint64_t seed) : state_(seed == 0 ? 0x9e3779b97f4a7c15ULL : seed) {}

    std::uint64_t next() {
        state_ ^= state_ << 13;
        state_ ^= state_ >> 7;
        state_ ^= state_ << 17;
        return state_;
    }

    std::size_t range(std::size_t low, std::size_t high) {
        if (high <= low) {
            return low;
        }
        return low + static_cast<std::size_t>(next() % (high - low + 1));
    }

private:
    std::uint64_t state_;
};

struct TruthRow {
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

struct GenerationRow {
    std::string source;
    std::uint64_t doc_seq{};
    std::uint32_t occurrence{};
    std::string interface_id;
    std::string generation;
    std::string decision;
    std::string reason;
};

struct ValueRow {
    std::string source;
    std::uint64_t doc_seq{};
    std::uint32_t occurrence{};
    std::string interface_id;
    std::string field;
    std::string value;
    std::string status;
};

struct GeneratedSource {
    std::string data;
    std::vector<TruthRow> documents;
    std::vector<GenerationRow> generations;
    std::vector<ValueRow> values;
};

struct Decision {
    std::string generation;
    std::string decision;
    std::string reason;
};

Decision decide(std::map<std::string, std::string>& current, const std::string& interface_id,
                const std::string& generation, bool explicit_reset) {
    const auto found = current.find(interface_id);
    if (found == current.end()) {
        current[interface_id] = generation;
        return {generation, "first", "first-interface-observation"};
    }
    if (explicit_reset) {
        found->second = generation;
        return {generation, "reset", "explicit-reset-marker"};
    }
    if (found->second != generation) {
        found->second = generation;
        return {generation, "reset", "generation-changed"};
    }
    return {generation, "continuation", "same-generation"};
}

std::string attribute(std::string_view name, std::string_view value) {
    std::string result;
    result.reserve(name.size() + value.size() + 4);
    result.push_back(' ');
    result.append(name);
    result.append("=\"");
    result.append(value);
    result.push_back('"');
    return result;
}

std::string make_sensor(const std::string& interface_id, std::uint64_t generation,
                        std::uint64_t seq, bool reset, bool nested, std::size_t value_index,
                        bool temp_only = false) {
    std::string sensor = "<sensor";
    sensor.append(attribute("interface", interface_id));
    sensor.append(attribute("generation", std::to_string(generation)));
    sensor.append(attribute("seq", std::to_string(seq)));
    if (reset) {
        sensor.append(attribute("reset", "1"));
    }

    const auto& temp = temperatures[value_index % temperatures.size()];
    const auto& wave = waves[value_index % waves.size()];
    const auto& lat = latitudes[value_index % latitudes.size()];
    const auto& lon = longitudes[value_index % longitudes.size()];
    if (nested) {
        sensor.push_back('>');
        sensor.append("<temp>");
        sensor.append(temp);
        sensor.append("</temp>");
        if (!temp_only) {
            sensor.append("<wave>");
            sensor.append(wave);
            sensor.append("</wave><lat>");
            sensor.append(lat);
            sensor.append("</lat><lon>");
            sensor.append(lon);
            sensor.append("</lon>");
        }
        sensor.append("</sensor>");
    } else {
        sensor.append(attribute("temp", temp));
        if (!temp_only) {
            sensor.append(attribute("wave", wave));
            sensor.append(attribute("lat", lat));
            sensor.append(attribute("lon", lon));
        }
        sensor.append("/>");
    }
    return sensor;
}

void append_values(GeneratedSource& generated, const TruthRow& document,
                   std::uint32_t occurrence, const std::string& interface_id,
                   std::size_t value_index, bool temp_only) {
    const auto add = [&](std::string field, std::string_view value) {
        generated.values.push_back(
            {document.source, document.doc_seq, occurrence, interface_id, std::move(field),
             std::string(value), "valid"});
    };
    add("temp", temperatures[value_index % temperatures.size()]);
    if (!temp_only) {
        add("wave", waves[value_index % waves.size()]);
        add("lat", latitudes[value_index % latitudes.size()]);
        add("lon", longitudes[value_index % longitudes.size()]);
    }
}

void make_document(const std::string& source, std::size_t station_index, std::uint64_t seq,
                   std::map<std::string, std::string>& generations, bool adjacent,
                   GeneratedSource& generated, FixtureSummary& summary) {
    const bool normal_empty = seq % 100 == 10;
    const bool self_closing_empty = seq % 100 == 19;
    const bool single_field = seq % 100 == 8 || seq % 100 == 15 || seq % 100 == 22 ||
                              seq % 100 == 29;
    const bool nested = seq % 4 == 0 && !single_field;
    const bool explicit_reset = seq % 7 == 0 && !single_field;
    const bool generation_change = seq % 13 == 0;

    std::string document = "<obsdoc";
    document.append(attribute("buoy", source));
    document.append(attribute("station", stations[station_index % stations.size()]));
    const std::string document_id = source + "-D" + std::to_string(seq);
    document.append(attribute("doc", document_id));
    document.append(attribute("seq", std::to_string(seq)));

    TruthRow row;
    row.source = source;
    row.doc_seq = seq;
    row.start = generated.data.size();
    row.buoy = source;
    row.station = std::string(stations[station_index % stations.size()]);
    row.document_id = document_id;

    if (self_closing_empty) {
        document.append("/>");
    } else {
        document.push_back('>');
        if (!normal_empty) {
            std::uint32_t occurrence = 0;
            for (std::size_t i = 0; i < interfaces.size(); ++i) {
                if (single_field && i != 0) {
                    continue;
                }
                ++occurrence;
                const std::string interface_id(interfaces[i]);
                const auto found = generations.find(interface_id);
                std::uint64_t generation =
                    found == generations.end() ? 1 : std::stoull(found->second);
                if (generation_change && interface_id == "WAVE-01") {
                    generation += 1;
                }
                const Decision decision =
                    decide(generations, interface_id, std::to_string(generation), false);
                document.append(make_sensor(interface_id, generation, seq, false, nested,
                                            seq + i, single_field));
                generated.generations.push_back(
                    {source, seq, occurrence, interface_id, decision.generation,
                     decision.decision, decision.reason});
                append_values(generated, row, occurrence, interface_id, seq + i, single_field);
            }
            if (explicit_reset) {
                const auto found = generations.find("WAVE-01");
                const std::uint64_t generation = std::stoull(found->second) + 1;
                generations["WAVE-01"] = std::to_string(generation);
                ++occurrence;
                document.append(
                    make_sensor("WAVE-01", generation, seq, true, false, seq + 4));
                generated.generations.push_back(
                    {source, seq, occurrence, "WAVE-01", std::to_string(generation), "reset",
                     "explicit-reset-marker"});
                append_values(generated, row, occurrence, "WAVE-01", seq + 4, false);
            }
        }
        document.append("</obsdoc>");
    }

    row.end = row.start + document.size();
    if (generated.documents.empty()) {
        row.linkage = "first";
        row.gap_bytes = 0;
    } else {
        const std::uint64_t previous_end = generated.documents.back().end;
        row.gap_bytes = row.start - previous_end;
        row.linkage = row.gap_bytes == 0 ? "adjacent" : "separated";
    }
    generated.data.append(document);
    if (!adjacent) {
        generated.data.push_back('\n');
    }
    generated.documents.push_back(row);
    ++summary.documents;
    summary.bytes += document.size() + (adjacent ? 0 : 1);
}

void write_docs(const std::filesystem::path& path, const std::vector<TruthRow>& rows) {
    std::ofstream out(path);
    out << "# source\tdoc_seq\tstart\tend\tlinkage\tgap_bytes\tbuoy\tstation\tdocument_id\n";
    for (const auto& row : rows) {
        out << row.source << '\t' << row.doc_seq << '\t' << row.start << '\t' << row.end << '\t'
            << row.linkage << '\t' << row.gap_bytes << '\t' << row.buoy << '\t' << row.station
            << '\t' << row.document_id << '\n';
    }
}

void write_generations(const std::filesystem::path& path,
                       const std::vector<GenerationRow>& rows) {
    std::ofstream out(path);
    out << "# source\tdoc_seq\toccurrence\tinterface\tgeneration\tdecision\treason\n";
    for (const auto& row : rows) {
        out << row.source << '\t' << row.doc_seq << '\t' << row.occurrence << '\t'
            << row.interface_id << '\t' << row.generation << '\t' << row.decision << '\t'
            << row.reason << '\n';
    }
}

void write_values(const std::filesystem::path& path, const std::vector<ValueRow>& rows) {
    std::ofstream out(path);
    out << "# source\tdoc_seq\toccurrence\tinterface\tfield\tvalue\tstatus\n";
    for (const auto& row : rows) {
        out << row.source << '\t' << row.doc_seq << '\t' << row.occurrence << '\t'
            << row.interface_id << '\t' << row.field << '\t' << row.value << '\t' << row.status
            << '\n';
    }
}

std::vector<std::size_t> cut_points(std::string_view data, std::string_view mode,
                                    std::uint64_t seed) {
    std::vector<std::size_t> points;
    const std::size_t size = data.size();
    if (mode == "whole") {
        return {size};
    }
    if (mode == "byte") {
        points.reserve(size);
        for (std::size_t i = 1; i <= size; ++i) {
            points.push_back(i);
        }
        return points;
    }
    if (mode == "ultra") {
        Rng rng(seed);
        std::size_t cursor = 0;
        while (cursor < size) {
            cursor = std::min(size, cursor + rng.range(1, 24));
            points.push_back(cursor);
        }
        return points;
    }
    if (mode == "half-tag") {
        std::size_t cursor = 0;
        while (cursor < size) {
            const std::size_t open = data.find('<', cursor);
            if (open == std::string_view::npos) {
                break;
            }
            char quote = '\0';
            std::size_t close = open + 1;
            while (close < size) {
                const char ch = data[close];
                if (quote != '\0') {
                    if (ch == quote) {
                        quote = '\0';
                    }
                } else if (ch == '"' || ch == '\'') {
                    quote = ch;
                } else if (ch == '>') {
                    break;
                }
                ++close;
            }
            if (close >= size) {
                break;
            }
            if (close > open + 3) {
                const std::size_t mid = open + (close - open) / 2;
                if (mid > cursor) {
                    points.push_back(mid);
                }
                if (close + 1 > mid) {
                    points.push_back(close + 1);
                }
            } else if (close + 1 > cursor) {
                points.push_back(close + 1);
            }
            cursor = close + 1;
        }
    } else if (mode == "numeric") {
        for (std::size_t i = 0; i < size; ++i) {
            if (data[i] != '-' && data[i] != '.' && data[i] != 'e' && data[i] != 'E') {
                continue;
            }
            std::size_t end = i + 1;
            if ((data[i] == 'e' || data[i] == 'E') && end < size &&
                (data[end] == '+' || data[end] == '-')) {
                ++end;
            }
            if (end < size && data[end] >= '0' && data[end] <= '9') {
                points.push_back(end);
            }
        }
    } else if (mode == "chinese") {
        std::size_t sequence = 0;
        for (std::size_t i = 0; i < size; ++i) {
            const unsigned char byte = static_cast<unsigned char>(data[i]);
            if (byte < 0x80U) {
                continue;
            }
            if ((byte & 0xe0U) == 0xc0U && i + 1 < size) {
                if (++sequence % 9 == 0) {
                    points.push_back(i + 1);
                }
            } else if ((byte & 0xf0U) == 0xe0U && i + 2 < size) {
                if (++sequence % 9 == 0) {
                    points.push_back(i + 1);
                    points.push_back(i + 2);
                }
            }
        }
    } else {
        throw std::runtime_error("unknown split mode: " + std::string(mode));
    }

    std::size_t cursor = 0;
    std::vector<std::size_t> result;
    for (const std::size_t point : points) {
        if (point <= cursor || point > size) {
            continue;
        }
        while (point - cursor > 96) {
            cursor += 96;
            result.push_back(cursor);
        }
        result.push_back(point);
        cursor = point;
    }
    if (cursor < size) {
        while (size - cursor > 96) {
            cursor += 96;
            result.push_back(cursor);
        }
        result.push_back(size);
    }
    return result;
}

struct RawChunk {
    char kind{'C'};
    std::string source;
    std::uint64_t offset{};
    std::uint64_t length{};
};

std::vector<RawChunk> source_chunks(std::string_view source, std::string_view data,
                                    std::string_view mode, std::uint64_t seed) {
    std::vector<RawChunk> chunks;
    const auto cuts = cut_points(data, mode, seed);
    std::size_t cursor = 0;
    bool snapshot_placed = false;
    for (const std::size_t cut : cuts) {
        if (!snapshot_placed && cut >= data.size() / 2) {
            RawChunk snapshot;
            snapshot.kind = 'S';
            snapshot.source = std::string(source);
            chunks.push_back(snapshot);
            snapshot_placed = true;
        }
        RawChunk chunk;
        chunk.source = std::string(source);
        chunk.offset = cursor;
        chunk.length = cut - cursor;
        chunks.push_back(std::move(chunk));
        cursor = cut;
    }
    return chunks;
}

void write_chunks(const std::filesystem::path& path, const std::vector<RawChunk>& chunks) {
    std::ofstream out(path);
    out << "# kind\tseq\tsource\toffset\tlength\n";
    std::uint64_t seq = 0;
    for (const auto& chunk : chunks) {
        out << chunk.kind << '\t' << seq++ << '\t' << chunk.source << '\t' << chunk.offset << '\t'
            << chunk.length << '\n';
    }
}

}  // namespace

FixtureSummary generate_fixture(const FixtureOptions& options) {
    std::filesystem::create_directories(options.output_dir / "streams");
    std::filesystem::create_directories(options.output_dir / "scenarios");

    FixtureSummary summary;
    summary.streams = options.streams;
    std::vector<TruthRow> all_docs;
    std::vector<GenerationRow> all_generations;
    std::vector<ValueRow> all_values;
    std::map<std::string, std::size_t> stream_sizes;

    for (std::size_t source_index = 0; source_index < options.streams; ++source_index) {
        const std::string source = "B" + std::to_string(source_index + 1);
        GeneratedSource generated;
        std::map<std::string, std::string> generations;
        for (std::size_t doc_index = 0; doc_index < options.docs_per_stream; ++doc_index) {
            const std::uint64_t seq = doc_index + 1;
            make_document(source, source_index, seq, generations, seq % 5 != 0, generated,
                          summary);
        }

        std::ofstream stream_out(options.output_dir / "streams" / (source + ".bin"),
                                 std::ios::binary);
        stream_out.write(generated.data.data(),
                         static_cast<std::streamsize>(generated.data.size()));
        stream_sizes[source] = generated.data.size();

        all_docs.insert(all_docs.end(), generated.documents.begin(),
                        generated.documents.end());
        all_generations.insert(all_generations.end(), generated.generations.begin(),
                               generated.generations.end());
        all_values.insert(all_values.end(), generated.values.begin(), generated.values.end());
    }

    write_docs(options.output_dir / "truth_docs.tsv", all_docs);
    write_generations(options.output_dir / "truth_gen.tsv", all_generations);
    write_values(options.output_dir / "truth_values.tsv", all_values);
    summary.sensor_decisions = all_generations.size();
    summary.values = all_values.size();

    std::ofstream manifest(options.output_dir / "manifest.json");
    manifest << "{\n  \"schema\":\"gsb-fixture-v1\",\n";
    manifest << "  \"seed\":" << options.seed << ",\n";
    manifest << "  \"docs\":" << summary.documents << ",\n";
    manifest << "  \"streams\":" << summary.streams << ",\n";
    manifest << "  \"split_modes\":[\"whole\",\"byte\",\"half-tag\",\"numeric\",\"chinese\","
                "\"ultra\"],\n";
    manifest << "  \"stream_bytes\":{";
    bool first = true;
    for (const auto& [source, bytes] : stream_sizes) {
        if (!first) {
            manifest << ',';
        }
        first = false;
        manifest << "\"" << source << "\":" << bytes;
    }
    manifest << "}\n}\n";
    return summary;
}

void build_chunk_plans(const std::filesystem::path& fixture_dir, std::uint64_t seed) {
    std::map<std::string, std::string> streams;
    for (const auto& entry : std::filesystem::directory_iterator(fixture_dir / "streams")) {
        if (!entry.is_regular_file() || entry.path().extension() != ".bin") {
            continue;
        }
        std::ifstream input(entry.path(), std::ios::binary);
        streams.emplace(entry.path().stem().string(),
                        std::string(std::istreambuf_iterator<char>(input),
                                    std::istreambuf_iterator<char>()));
    }
    static constexpr std::array<std::string_view, 6> modes = {
        "whole", "byte", "half-tag", "numeric", "chinese", "ultra"};
    for (const auto mode : modes) {
        std::vector<std::vector<RawChunk>> per_source;
        for (const auto& [source, data] : streams) {
            per_source.push_back(source_chunks(source, data, mode, seed + fnv1a64(source)));
        }
        std::vector<RawChunk> combined;
        std::size_t max_chunks = 0;
        for (const auto& source : per_source) {
            max_chunks = std::max(max_chunks, source.size());
        }
        for (std::size_t index = 0; index < max_chunks; ++index) {
            for (const auto& source : per_source) {
                if (index < source.size()) {
                    combined.push_back(source[index]);
                }
            }
        }
        const auto directory = fixture_dir / "scenarios" / std::string(mode);
        std::filesystem::create_directories(directory);
        write_chunks(directory / "chunks.tsv", combined);
    }
}

}  // namespace gsb
