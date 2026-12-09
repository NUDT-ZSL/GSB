#include "../src/court_parser.h"

#include <cstdint>
#include <cstdio>
#include <random>
#include <string>
#include <vector>

using namespace courtstream;

namespace {

class CollectSink : public RecordSink {
public:
    std::vector<FieldRecord> fields;
    std::vector<ResendItem> resends;

    void onObjectStarted(u64, u64) override {}
    void onObjectCompleted(u64, u64, u64, u64) override {}
    void onField(const FieldRecord &record) override { fields.push_back(record); }
    void onResend(const ResendItem &item) override { resends.push_back(item); }
};

bool sameField(const FieldRecord &left, const FieldRecord &right) {
    return left.object_index == right.object_index &&
           left.field_index == right.field_index &&
           left.path == right.path &&
           left.value_type == right.value_type &&
           left.lexical_type == right.lexical_type &&
           left.value_json == right.value_json &&
           left.partial_value_json == right.partial_value_json &&
           left.raw_lexeme == right.raw_lexeme &&
           left.has_key == right.has_key &&
           left.key_start_byte == right.key_start_byte &&
           left.key_end_byte == right.key_end_byte &&
           left.start_byte == right.start_byte &&
           left.end_byte == right.end_byte &&
           left.evidence_start_byte == right.evidence_start_byte &&
           left.evidence_end_byte == right.evidence_end_byte &&
           left.verdict == right.verdict &&
           left.reason_code == right.reason_code &&
           left.reason == right.reason;
}

bool sameResend(const ResendItem &left, const ResendItem &right) {
    return left.object_index == right.object_index &&
           left.field_index == right.field_index &&
           left.path == right.path &&
           left.category == right.category &&
           left.reason == right.reason &&
           left.start_byte == right.start_byte &&
           left.end_byte == right.end_byte &&
           left.basis_start_byte == right.basis_start_byte &&
           left.basis_end_byte == right.basis_end_byte;
}

const std::string &sampleBytes() {
    static const std::string sample = R"JSON(
{"message_id":"FUZZ-1","turn_id":"r-fuzz",
"speaker_name":"张\\u4e09\\\\u56db","unicode":"\u738b\u4e94",
"text":"跨块中文与👨‍⚖️表情和多层\\反斜杠","timestamp":1.7338e9,
"bad_exp":2E+,"leading":-007,"trailing":123abc,"empty":{},
"nested":{"city":"北京","tags":["甲",3.5,true,null,[]]},
"long":"庭审记录填充内容。"}{"message_id":"FUZZ-2","empty_root":{}}
)JSON";
    return sample;
}

void feedWhole(const std::string &data, CollectSink &sink) {
    StreamParser parser(sink);
    parser.feed(reinterpret_cast<const u8 *>(data.data()), data.size());
    parser.finish();
}

} // namespace

int main() {
    const std::string &data = sampleBytes();
    CollectSink reference_sink;
    feedWhole(data, reference_sink);

    constexpr int plans = 500;
    for (int seed = 1; seed <= plans; ++seed) {
        CollectSink cut_sink;
        StreamParser parser(cut_sink);
        std::mt19937 rng(static_cast<unsigned>(seed * 2654435761u));
        size_t position = 0;
        while (position < data.size()) {
            size_t span;
            const int distribution = seed % 5;
            if (distribution == 0) {
                span = 1;
            } else if (distribution == 1) {
                span = 1 + rng() % 16;
            } else if (distribution == 2) {
                span = 1 + rng() % 256;
            } else if (distribution == 3) {
                span = 1 + rng() % 4096;
            } else {
                span = 1 + rng() % 64;
            }
            span = std::min(span, data.size() - position);
            parser.feed(reinterpret_cast<const u8 *>(data.data() + position), span);
            position += span;
        }
        parser.finish();

        if (cut_sink.fields.size() != reference_sink.fields.size()) {
            std::fprintf(stderr, "fuzz seed %d field count %zu != %zu\n",
                         seed, cut_sink.fields.size(),
                         reference_sink.fields.size());
            return 1;
        }
        for (size_t i = 0; i < reference_sink.fields.size(); ++i) {
            if (!sameField(cut_sink.fields[i], reference_sink.fields[i])) {
                std::fprintf(stderr, "fuzz seed %d field %zu differs: %s\n",
                             seed, i, reference_sink.fields[i].path.c_str());
                return 1;
            }
        }
        if (cut_sink.resends.size() != reference_sink.resends.size()) {
            std::fprintf(stderr, "fuzz seed %d resend count differs\n", seed);
            return 1;
        }
        for (size_t i = 0; i < reference_sink.resends.size(); ++i) {
            if (!sameResend(cut_sink.resends[i], reference_sink.resends[i])) {
                std::fprintf(stderr, "fuzz seed %d resend %zu differs\n",
                             seed, i);
                return 1;
            }
        }
    }

    std::printf("fuzz cuts ok: %d random plans, %zu reference fields, %zu resends\n",
                plans, reference_sink.fields.size(), reference_sink.resends.size());
    return 0;
}
