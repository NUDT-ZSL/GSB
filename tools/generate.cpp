#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <vector>

namespace {

using u64 = std::uint64_t;

struct EntrySeed {
    u64 id;
    std::string volume;
    std::string text;
    u64 records;
    bool active;
};

struct QuerySeed {
    u64 query_id;
    std::string batch_id;
    std::string fragment;
    u64 weight;
};

struct Options {
    u64 entries = 10000;
    u64 queries = 2000;
    u64 duplicates_percent = 20;
    u64 seed = 1;
    u64 batches = 8;
    u64 void_percent = 5;
    u64 max_codepoints = 12;
    std::string out_dir = "generated";
};

u64 positive(const std::string& text, const std::string& name, bool allow_zero = false) {
    std::size_t used = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &used, 10);
    } catch (const std::exception&) {
        throw std::runtime_error(name + " expects an integer");
    }
    if (used != text.size() || (!allow_zero && value == 0)) {
        throw std::runtime_error(name + " has invalid range");
    }
    return static_cast<u64>(value);
}

Options parse(int argc, char** argv) {
    Options options;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (i + 1 >= argc) {
            throw std::runtime_error("missing value for " + arg);
        }
        const std::string value = argv[++i];
        if (arg == "--entries") {
            options.entries = positive(value, arg);
        } else if (arg == "--queries") {
            options.queries = positive(value, arg, true);
        } else if (arg == "--duplicates") {
            options.duplicates_percent = positive(value, arg, true);
        } else if (arg == "--seed") {
            options.seed = positive(value, arg, true);
        } else if (arg == "--batches") {
            options.batches = positive(value, arg);
        } else if (arg == "--void-percent") {
            options.void_percent = positive(value, arg, true);
        } else if (arg == "--max-codepoints") {
            options.max_codepoints = positive(value, arg);
        } else if (arg == "--out-dir") {
            options.out_dir = value;
        } else {
            throw std::runtime_error("unknown option " + arg);
        }
    }
    if (options.duplicates_percent > 100 || options.void_percent > 100) {
        throw std::runtime_error("percent options must be in 0..100");
    }
    return options;
}

std::string utf8_codepoint(std::uint32_t codepoint) {
    std::string out;
    if (codepoint < 0x80) {
        out.push_back(static_cast<char>(codepoint));
    } else if (codepoint < 0x800) {
        out.push_back(static_cast<char>(0xc0 | (codepoint >> 6)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
    } else {
        out.push_back(static_cast<char>(0xe0 | (codepoint >> 12)));
        out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3f)));
        out.push_back(static_cast<char>(0x80 | (codepoint & 0x3f)));
    }
    return out;
}

std::string random_text(std::mt19937_64& rng, u64 max_codepoints) {
    std::uniform_int_distribution<u64> length_dist(1, max_codepoints);
    std::uniform_int_distribution<std::uint32_t> glyph_dist(0x4e00U, 0x9fffU);
    std::string text;
    const u64 length = length_dist(rng);
    text.reserve(length * 3);
    for (u64 i = 0; i < length; ++i) {
        text += utf8_codepoint(glyph_dist(rng));
    }
    return text;
}

std::vector<std::size_t> codepoint_starts(const std::string& text) {
    std::vector<std::size_t> starts;
    for (std::size_t i = 0; i < text.size(); ++i) {
        if ((static_cast<unsigned char>(text[i]) & 0xc0U) != 0x80U) {
            starts.push_back(i);
        }
    }
    return starts;
}

std::string suffix_codepoints(const std::string& text, u64 count) {
    const std::vector<std::size_t> starts = codepoint_starts(text);
    if (starts.empty() || count == 0) {
        return std::string();
    }
    const u64 available = starts.size();
    const u64 take = std::min(count, available);
    return text.substr(starts[available - take]);
}

std::string batch_name(u64 index, const Options& options) {
    std::ostringstream out;
    out << "b-" << std::setw(3) << std::setfill('0') << (index % options.batches);
    return out.str();
}

void write_entries(const std::string& path, const std::vector<EntrySeed>& entries) {
    std::ofstream out(path, std::ios::binary);
    out << "entry_id\tvolume\ttext\trecord_count\tstatus\n";
    for (const EntrySeed& entry : entries) {
        out << entry.id << '\t' << entry.volume << '\t' << entry.text << '\t'
            << entry.records << '\t' << (entry.active ? "active" : "void") << '\n';
    }
}

std::string query_header() {
    return "query_id\tbatch_id\tfragment\tweight\n";
}

void write_queries(const std::string& path, const std::vector<QuerySeed>& queries) {
    std::ofstream out(path, std::ios::binary);
    out << query_header();
    for (const QuerySeed& query : queries) {
        out << query.query_id << '\t' << query.batch_id << '\t' << query.fragment
            << '\t' << query.weight << '\n';
    }
}

std::string make_fragment(const std::vector<EntrySeed>& entries,
                          std::mt19937_64& rng, u64 mode) {
    std::uniform_int_distribution<std::size_t> entry_dist(0, entries.size() - 1);
    std::uniform_int_distribution<u64> length_dist(1, 4);
    std::uniform_int_distribution<std::uint32_t> glyph_dist(0x4e00U, 0x9fffU);
    const EntrySeed& entry = entries[entry_dist(rng)];
    if (mode == 0) {
        return std::string();
    }
    if (mode == 1) {
        return entry.text;
    }
    if (mode == 2) {
        return suffix_codepoints(entry.text, length_dist(rng));
    }
    if (mode == 3) {
        return entry.text + utf8_codepoint(glyph_dist(rng)) +
               utf8_codepoint(glyph_dist(rng));
    }
    std::string fragment;
    const u64 length = 2 + length_dist(rng);
    for (u64 i = 0; i < length; ++i) {
        fragment += utf8_codepoint(glyph_dist(rng));
    }
    return fragment;
}

} // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse(argc, argv);
        std::filesystem::create_directories(options.out_dir);
        std::filesystem::create_directories(options.out_dir + "/batches");

        std::mt19937_64 rng(options.seed);
        std::uniform_int_distribution<u64> record_dist(0, 20);
        std::uniform_int_distribution<u64> percent_dist(0, 99);
        std::uniform_int_distribution<u64> weight_dist(1, 100);

        std::vector<EntrySeed> entries;
        entries.reserve(options.entries);
        std::unordered_set<std::string> seen_texts;
        seen_texts.reserve(options.entries * 2);
        for (u64 id = 1; id <= options.entries; ++id) {
            std::string text = random_text(rng, options.max_codepoints);
            while (!seen_texts.insert(text).second) {
                text = random_text(rng, options.max_codepoints);
            }
            EntrySeed entry;
            entry.id = id;
            std::ostringstream volume;
            volume << "卷-" << std::setw(4) << std::setfill('0') << (id % 97 + 1);
            entry.volume = volume.str();
            entry.text = std::move(text);
            entry.records = record_dist(rng);
            entry.active = percent_dist(rng) >= options.void_percent;
            entries.push_back(std::move(entry));
        }
        write_entries(options.out_dir + "/entries.tsv", entries);

        std::vector<QuerySeed> queries;
        queries.reserve(options.queries);
        std::vector<std::string> fragment_history;
        for (u64 q = 0; q < options.queries; ++q) {
            std::string fragment;
            const bool force_edge = q < 5;
            const bool reuse =
                !force_edge && !fragment_history.empty() &&
                percent_dist(rng) < options.duplicates_percent;
            if (reuse) {
                std::uniform_int_distribution<std::size_t> history_dist(
                    0, fragment_history.size() - 1);
                fragment = fragment_history[history_dist(rng)];
            } else if (force_edge) {
                fragment = make_fragment(entries, rng, static_cast<u64>(q));
            } else {
                fragment = make_fragment(entries, rng, 1 + (percent_dist(rng) % 5));
            }
            fragment_history.push_back(fragment);
            QuerySeed query;
            query.query_id = q + 1;
            query.batch_id = batch_name(q * 7 + options.seed, options);
            query.fragment = std::move(fragment);
            query.weight = weight_dist(rng);
            queries.push_back(std::move(query));
        }

        write_queries(options.out_dir + "/queries.tsv", queries);

        std::shuffle(queries.begin(), queries.end(), rng);
        write_queries(options.out_dir + "/queries_reordered.tsv", queries);

        std::vector<std::vector<QuerySeed>> batches_by_name(options.batches);
        for (const QuerySeed& query : queries) {
            std::size_t number = 0;
            const std::size_t dash = query.batch_id.find('-');
            if (dash != std::string::npos) {
                number = static_cast<std::size_t>(
                    std::stoull(query.batch_id.substr(dash + 1)));
            }
            batches_by_name[number % options.batches].push_back(query);
        }
        for (std::size_t i = 0; i < options.batches; ++i) {
            std::ostringstream path;
            path << options.out_dir << "/batches/" << batch_name(i, options) << ".tsv";
            write_queries(path.str(), batches_by_name[i]);
        }

        std::set<std::string> unique_fragments;
        for (const QuerySeed& query : queries) {
            unique_fragments.insert(query.fragment);
        }
        const double duplicate_ratio =
            queries.empty()
                ? 0.0
                : 1.0 - static_cast<double>(unique_fragments.size()) /
                            static_cast<double>(queries.size());
        std::ofstream manifest(options.out_dir + "/manifest.tsv", std::ios::binary);
        manifest << "entry_count\tquery_count\tconfigured_duplicate_percent\t"
                    "actual_duplicate_ratio\tbatch_count\tvoid_percent\tseed\t"
                    "entries_sha_placeholder\tqueries_file\treordered_file\n"
                 << entries.size() << '\t' << queries.size() << '\t'
                 << options.duplicates_percent << '\t' << duplicate_ratio << '\t'
                 << options.batches << '\t' << options.void_percent << '\t'
                 << options.seed << "\t-\tqueries.tsv\tqueries_reordered.tsv\n";
        std::cout << std::setprecision(10) << "generated entries=" << entries.size()
                  << " queries=" << queries.size()
                  << " unique_fragments=" << unique_fragments.size()
                  << " duplicate_ratio=" << duplicate_ratio
                  << " out=" << options.out_dir << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "generate: " << error.what() << '\n';
        return 1;
    }
}
