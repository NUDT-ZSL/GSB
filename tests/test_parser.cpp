#include "gsb/gsb.hpp"

#include <cassert>
#include <iostream>
#include <string>
#include <vector>

namespace {

struct Capture final : gsb::Sink {
    std::vector<gsb::DocumentEvent> documents;
    std::vector<gsb::SensorEvent> sensors;
    std::vector<gsb::ValueEvent> values;
    std::vector<gsb::PendingEvent> pending;

    void on_document(const gsb::DocumentEvent& event) override {
        documents.push_back(event);
    }
    void on_sensor(const gsb::SensorEvent& event) override {
        sensors.push_back(event);
    }
    void on_value(const gsb::ValueEvent& event) override {
        values.push_back(event);
    }
    void on_pending(const gsb::PendingEvent& event) override {
        pending.push_back(event);
    }
};

void test_byte_feed_adjacent_and_pending() {
    const std::string first =
        "<obsdoc buoy=\"B1\" station=\"青岛站\" doc=\"D1\" seq=\"1\">"
        "<sensor interface=\"TEMP-01\" generation=\"1\" seq=\"1\" temp=\"-12.5\"/>"
        "</obsdoc>";
    const std::string second =
        "<obsdoc buoy=\"B1\" station=\"青岛站\" doc=\"D2\" seq=\"2\"></obsdoc>";
    const std::string stream = first + second;

    Capture capture;
    gsb::StreamParser parser("B1", capture);
    std::size_t cut = 0;
    for (std::size_t i = 0; i < stream.size(); ++i) {
        if (stream[i] == '-' && cut == 0) {
            cut = i;
        }
        parser.feed_byte(stream[i]);
        if (i + 1 == cut + 1) {
            parser.snapshot();
        }
    }
    parser.finish();

    assert(capture.documents.size() == 2);
    assert(capture.documents[0].start == 0);
    assert(capture.documents[0].end == first.size());
    assert(capture.documents[1].linkage == "adjacent");
    assert(capture.documents[1].start == first.size());
    assert(capture.sensors.size() == 2);
    assert(capture.sensors[0].generation == "1");
    assert(capture.sensors[0].decision == gsb::Decision::First);
    assert(capture.sensors[1].decision == gsb::Decision::Boundary);
    assert(capture.values.size() == 1);
    assert(capture.values[0].value == "-12.5");
    assert(capture.pending.size() == 1);
    assert(capture.pending[0].fields.size() == 1);
    assert(capture.pending[0].fields[0].tail == "-");
    assert(gsb::is_valid_number("-12.5"));
    assert(gsb::is_valid_number("0"));
    assert(gsb::is_valid_number("1.2e+2"));
    assert(!gsb::is_valid_number("-"));
    assert(!gsb::is_valid_number("1."));
}

void test_generation_reset_and_continuation() {
    Capture capture;
    gsb::MultiplexIngest ingest(capture);
    ingest.feed("B2",
                "<obsdoc buoy=\"B2\" station=\"站\" doc=\"D1\" seq=\"1\">"
                "<sensor interface=\"WAVE-01\" generation=\"1\" temp=\"0\"/>"
                "</obsdoc>\n");
    ingest.feed("B2",
                "<obsdoc buoy=\"B2\" station=\"站\" doc=\"D2\" seq=\"2\">"
                "<sensor interface=\"WAVE-01\" generation=\"1\" temp=\"1\"/>"
                "<sensor interface=\"WAVE-01\" generation=\"2\" reset=\"1\" temp=\"2\"/>"
                "</obsdoc>\n");
    ingest.feed("B2",
                "<obsdoc buoy=\"B2\" station=\"站\" doc=\"D3\" seq=\"3\">"
                "<sensor interface=\"WAVE-01\" generation=\"3\" temp=\"3\"/>"
                "</obsdoc>\n");
    ingest.finish();

    assert(capture.sensors.size() == 4);
    assert(capture.sensors[0].decision == gsb::Decision::First);
    assert(capture.sensors[1].decision == gsb::Decision::Continuation);
    assert(capture.sensors[2].decision == gsb::Decision::Reset);
    assert(capture.sensors[2].reason == "explicit-reset-marker");
    assert(capture.sensors[3].decision == gsb::Decision::Reset);
    assert(capture.sensors[3].reason == "generation-changed");
}

void test_self_closing_root_and_exponent_tail() {
    Capture capture;
    gsb::StreamParser parser("B5", capture);
    const std::string empty_root =
        "<obsdoc buoy=\"B5\" station=\"东海浮标站\" doc=\"B5-D1\" seq=\"1\"/>";
    const std::string numeric =
        "<obsdoc buoy=\"B5\" station=\"东海浮标站\" doc=\"B5-D2\" seq=\"2\">"
        "<sensor interface=\"TEMP-01\" generation=\"1\" temp=\"1.2e-2\"/>"
        "</obsdoc>";

    parser.feed(empty_root);
    parser.feed(numeric.substr(0, numeric.find("\"1.2e-") + 6));
    parser.snapshot();
    parser.feed(numeric.substr(numeric.find("\"1.2e-") + 6));
    parser.finish();

    assert(capture.documents.size() == 2);
    assert(capture.documents[0].end == empty_root.size());
    assert(capture.documents[0].linkage == "first");
    assert(capture.documents[1].linkage == "adjacent");
    assert(capture.sensors.size() == 2);
    assert(capture.sensors[0].decision == gsb::Decision::Boundary);
    assert(capture.sensors[1].decision == gsb::Decision::First);
    assert(capture.pending.size() == 1);
    assert(capture.pending[0].fields.size() == 1);
    assert(capture.pending[0].fields[0].tail == "1.2e-");
    assert(capture.values.size() == 1);
    assert(capture.values[0].value == "1.2e-2");
    assert(capture.values[0].status == "valid");
}

}  // namespace

int main() {
    test_byte_feed_adjacent_and_pending();
    test_generation_reset_and_continuation();
    test_self_closing_root_and_exponent_tail();
    std::cout << "parser conformance tests passed\n";
    return 0;
}
