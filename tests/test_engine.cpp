#include "subtitle_gate/gate.hpp"

#include <cstring>
#include <iostream>
#include <sstream>
#include <string>

using namespace subtitle_gate;

namespace {

int failures = 0;

void check(bool condition, const std::string& message) {
    if (!condition) {
        std::cerr << "CHECK FAILED: " << message << '\n';
        ++failures;
    }
}

std::string make_frame(uint8_t type, uint32_t event_seq, uint8_t language,
                       const std::string& payload, uint8_t flags = 0) {
    std::string frame(kHeaderSize, '\0');
    std::memcpy(frame.data(), kMagic, sizeof(kMagic));
    frame[8] = kVersion;
    frame[9] = static_cast<char>(type);
    frame[10] = static_cast<char>((event_seq >> 24) & 0xFF);
    frame[11] = static_cast<char>((event_seq >> 16) & 0xFF);
    frame[12] = static_cast<char>((event_seq >> 8) & 0xFF);
    frame[13] = static_cast<char>(event_seq & 0xFF);
    frame[14] = static_cast<char>(language);
    frame[15] = static_cast<char>(flags);
    frame[16] = static_cast<char>((payload.size() >> 8) & 0xFF);
    frame[17] = static_cast<char>(payload.size() & 0xFF);
    frame += payload;
    return frame;
}

struct RunOutputs {
    std::ostringstream fragments;
    std::ostringstream ledger;
    std::ostringstream seals;
    std::ostringstream requests;
    GateStats stats;
};

RunOutputs run_mode(const std::string& stream, const std::string& mode, uint64_t fixed = 0) {
    RunOutputs output;
    GateConfig config;
    config.run_id = "unit";
    config.fixed_timestamp = "2026-01-01T00:00:00.000000Z";
    config.fragments_out = &output.fragments;
    config.ledger_out = &output.ledger;
    config.seals_out = &output.seals;
    config.requests_out = &output.requests;
    Gate gate(config);
    for_each_chunk(stream, mode, fixed, "", [&](size_t offset, size_t length) {
        gate.feed(reinterpret_cast<const unsigned char*>(stream.data() + offset), length);
    });
    gate.finish();
    output.stats = gate.stats();
    return output;
}

std::string representative_stream() {
    std::string stream;
    stream += make_frame(kEventStart, 1, kLanguageZh, "");
    stream += make_frame(kTextFragment, 1, kLanguageZh, "你好·直播");
    stream += make_frame(kEventStart, 1, kLanguageEn, "");
    stream += make_frame(kTextFragment, 1, kLanguageEn, "cafe\xCC\x81");
    stream += make_frame(kTextFragment, 1, kLanguageZh, "");
    stream += make_frame(kEventStart, 3, kLanguageZh, "");
    stream += make_frame(kTextFragment, 3, kLanguageZh, "好");
    stream += make_frame(kEventStart, 2, kLanguageZh, "");
    stream += make_frame(kCancelEvent, 2, kLanguageUnknown, "");
    stream += make_frame(kTextFragment, 2, kLanguageZh, "after-before-first");
    stream += make_frame(kEventStart, 4, kLanguageZh, "");
    stream += make_frame(kTextFragment, 4, kLanguageZh, "middle-before-cancel");
    stream += make_frame(kCancelEvent, 4, kLanguageUnknown, "");
    stream += make_frame(kTextFragment, 4, kLanguageZh, "middle-after-cancel");
    stream += make_frame(kEventStart, 6, kLanguageZh, "");
    stream += make_frame(kTextFragment, 6, kLanguageZh, "after-last-fragment");
    stream += make_frame(kCancelEvent, 6, kLanguageUnknown, "");
    stream += make_frame(kEventStart, 7, kLanguageZh, "");
    stream += make_frame(kTextFragment, 7, kLanguageZh, "next-event");
    return stream;
}

void test_utf8() {
    const unsigned char combining[] = {'e', 0xCC, 0x81};
    const Utf8Result combining_result = decode_utf8_strict(combining, sizeof(combining));
    check(combining_result.ok && combining_result.text == "e\xCC\x81", "combining mark decodes");

    const unsigned char two_byte_punct[] = {0xC2, 0xB7};
    const Utf8Result punct = decode_utf8_strict(two_byte_punct, sizeof(two_byte_punct));
    check(punct.ok && punct.text == "\xC2\xB7", "two-byte punctuation decodes");

    const unsigned char truncated[] = {0xE4, 0xB8};
    const Utf8Result truncated_result = decode_utf8_strict(truncated, sizeof(truncated));
    check(truncated_result.incomplete && !truncated_result.ok, "truncated UTF-8 detected");

    const unsigned char invalid[] = {0xFF};
    const Utf8Result invalid_result = decode_utf8_strict(invalid, sizeof(invalid));
    check(!invalid_result.ok && !invalid_result.incomplete, "invalid UTF-8 detected");
}

void test_chunk_equivalence_and_lifecycle() {
    const std::string stream = representative_stream();
    const RunOutputs whole = run_mode(stream, "whole");
    check(whole.stats.fragments == 9, "nine text fragments");
    check(whole.stats.deliveries == 6, "six deliverable non-empty owned fragments");
    check(whole.stats.seals == 3, "three cancellation seals");
    check(whole.stats.requests == 0, "representative stream has no resend requests");
    check(whole.stats.canceled_fragments == 2, "two post-cancel fragments suppressed");
    check(whole.stats.empty_fragments == 1, "empty fragment preserved but not delivered");
    check(whole.ledger.str().find("cafe\xCC\x81") != std::string::npos,
          "combining text is written as UTF-8");
    check(whole.seals.str().find("\"event_seq\":2") != std::string::npos, "event 2 sealed");
    check(whole.seals.str().find("\"delivered_fragment_count\":0") != std::string::npos,
          "before-first cancel has zero deliveries");
    check(whole.seals.str().find("\"event_seq\":4") != std::string::npos &&
          whole.seals.str().find("\"delivered_fragment_count\":1") != std::string::npos,
          "middle cancel seals two-channel-independent count");
    check(whole.seals.str().find("\"event_seq\":6") != std::string::npos &&
          whole.seals.str().find("\"last_delivered_byte_end\":") != std::string::npos,
          "after-last cancel records boundary");
    check(whole.fragments.str().find("\"event_seq\":7") != std::string::npos &&
          whole.fragments.str().find("\"decision\":\"screen\"") != std::string::npos,
          "next event remains attributable after cancellation");

    const std::vector<std::string> modes = {
        "byte", "start-mid", "utf8-mid", "burst", "fixed", "fixed:1", "fixed:7",
        "fixed:64", "fixed:4096"};
    for (const std::string& mode : modes) {
        const RunOutputs chunked = run_mode(stream, mode, mode == "fixed" ? 7 : 0);
        check(chunked.fragments.str() == whole.fragments.str(),
              "fragment output invariant under " + mode);
        check(chunked.ledger.str() == whole.ledger.str(),
              "ledger invariant under " + mode);
        check(chunked.seals.str() == whole.seals.str(),
              "seal invariant under " + mode);
        check(chunked.requests.str() == whole.requests.str(),
              "request invariant under " + mode);
        check(chunked.stats.deliveries == whole.stats.deliveries,
              "delivery count invariant under " + mode);
    }
}

void test_request_categories() {
    std::string stream;
    stream += make_frame(kEventStart, 100, kLanguageZh, "");
    stream += make_frame(kTextFragment, 100, kLanguageZh, "\xFF");
    stream += make_frame(kTextFragment, 101, kLanguageZh, "\xE4\xB8");
    stream += make_frame(kTextFragment, 99, kLanguageEn, "no-start");
    const RunOutputs output = run_mode(stream, "byte");
    check(output.stats.requests == 3, "three resend requests");
    check(output.stats.decode_failed_fragments == 2, "two character restoration failures");
    check(output.stats.unknown_owner_fragments == 1, "one unknown owner");
    check(output.requests.str().find("invalid_utf8") != std::string::npos, "invalid request reason");
    check(output.requests.str().find("incomplete_utf8") != std::string::npos, "incomplete request reason");
    check(output.requests.str().find("unknown_owner") != std::string::npos, "owner request reason");
    check(output.ledger.str().empty(), "bad/unknown fragments never enter ledger");
}

}  // namespace

int main() {
    test_utf8();
    test_chunk_equivalence_and_lifecycle();
    test_request_categories();
    if (failures != 0) {
        std::cerr << failures << " test(s) failed\n";
        return 1;
    }
    std::cout << "subtitle_tests: all checks passed\n";
    return 0;
}
