#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <string>
#include <vector>

#include "brm/stream_merger.hpp"
#include "brm/xml_text.hpp"

using namespace brm;

namespace {

std::vector<RecordResult> processWhole(const std::string& xml,
                                       ParserOptions options = {}) {
    std::vector<RecordResult> results;
    StreamMerger merger(std::move(options),
                        [&](const RecordResult& result) { results.push_back(result); });
    merger.feed(xml);
    merger.finish();
    return results;
}

std::vector<RecordResult> processChunks(const std::string& xml,
                                        const std::vector<std::size_t>& lengths,
                                        ParserOptions options = {}) {
    std::vector<RecordResult> results;
    StreamMerger merger(std::move(options),
                        [&](const RecordResult& result) { results.push_back(result); });
    std::size_t offset = 0;
    for (std::size_t length : lengths) {
        if (offset + length > xml.size()) {
            ADD_FAILURE() << "chunk sequence exceeds input";
            return results;
        }
        merger.feed(reinterpret_cast<const std::uint8_t*>(xml.data() + offset), length);
        offset += length;
    }
    EXPECT_EQ(offset, xml.size());
    merger.finish();
    return results;
}

std::vector<RecordResult> processByteByByte(const std::string& xml) {
    std::vector<RecordResult> results;
    StreamMerger merger({}, [&](const RecordResult& result) {
        results.push_back(result);
    });
    for (std::size_t i = 0; i < xml.size(); ++i) {
        merger.feed(reinterpret_cast<const std::uint8_t*>(xml.data() + i), 1);
    }
    merger.finish();
    return results;
}

const RecordResult* findRecord(const std::vector<RecordResult>& results,
                               const std::string& id) {
    for (const RecordResult& result : results) {
        if (result.record_id == id) return &result;
    }
    return nullptr;
}

bool sameSourceCore(const SourceSegment& a, const SourceSegment& b) {
    return a.kind == b.kind && a.text == b.text && a.range.begin == b.range.begin &&
           a.range.end == b.range.end && a.token_range.begin == b.token_range.begin &&
           a.token_range.end == b.token_range.end && a.path == b.path &&
           a.pending_id == b.pending_id;
}

void expectSameRecordCore(const RecordResult& expected, const RecordResult& actual) {
    EXPECT_EQ(actual.record_id, expected.record_id);
    EXPECT_EQ(actual.observation_point, expected.observation_point);
    EXPECT_EQ(actual.path, expected.path);
    EXPECT_EQ(actual.xpath, expected.xpath);
    EXPECT_EQ(actual.merged_text, expected.merged_text);
    EXPECT_EQ(actual.source_sequence, expected.source_sequence);
    EXPECT_EQ(actual.merge_source_sequence, expected.merge_source_sequence);
    EXPECT_EQ(actual.source_ranges, expected.source_ranges);
    EXPECT_EQ(actual.merge_source_ranges, expected.merge_source_ranges);
    EXPECT_EQ(actual.description_range, expected.description_range);
    ASSERT_EQ(actual.sources.size(), expected.sources.size());
    for (std::size_t i = 0; i < expected.sources.size(); ++i) {
        EXPECT_TRUE(sameSourceCore(expected.sources[i], actual.sources[i]))
            << "source " << i << " kind=" << expected.sources[i].kind;
    }
}

std::vector<std::size_t> fixedLengths(std::size_t size, std::size_t chunk) {
    std::vector<std::size_t> lengths;
    while (size > 0) {
        std::size_t current = std::min(chunk, size);
        lengths.push_back(current);
        size -= current;
    }
    return lengths;
}

} // namespace

TEST(XmlTextTest, DecodesEntitiesAndNormalizesLineEndings) {
    bool valid = false;
    std::string error;
    EXPECT_EQ(decodeXmlText("A &amp; B &lt;C&gt; &quot;Q&quot; &apos;A&apos;",
                            &valid, &error),
              "A & B <C> \"Q\" 'A'");
    EXPECT_TRUE(valid);
    EXPECT_EQ(decodeXmlText("&#x4E2D;&#25991;", &valid, &error), "中文");
    EXPECT_TRUE(valid);
    std::string invalid_decoded = decodeXmlText("&not_a_real;", &valid, &error);
    EXPECT_FALSE(valid);
    EXPECT_EQ(invalid_decoded, "&not_a_real;");
    EXPECT_EQ(normalizeXmlLineEndings("a\r\nb\rc\nd"), "a\nb\nc\nd");
    EXPECT_EQ(firstUtf8ByteDifference("abc", "axc"), 1U);
    EXPECT_EQ(firstUtf8ByteDifference("abc", "ab"), 2U);
}

TEST(MergerTest, MergesAlternatingPlainAndCDataWithExactSemantics) {
    const std::string xml =
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<bird-ringing-batch>"
        "<record id=\"BR-001\" station=\"ST-07\">"
        "<ringing><species>白头鹎</species></ringing>"
        "<effort net-hours=\"12\"/>"
        "<description>\n"
        "  普通开头 &amp; &lt; &#x4E2D;\n"
        "<![CDATA[<鸟> &amp; raw ]]>\n"
        "  CDATA 后行首缩进保留\n"
        "</description>"
        "</record>"
        "</bird-ringing-batch>";

    auto whole = processWhole(xml);
    ASSERT_EQ(whole.size(), 1U);
    const RecordResult& record = whole.front();
    EXPECT_EQ(record.status, kStatusReady);
    EXPECT_EQ(record.record_id, "BR-001");
    EXPECT_EQ(record.observation_point, "ST-07");
    EXPECT_EQ(record.path, "/bird-ringing-batch/record[1]/description");
    EXPECT_EQ(record.xpath,
              "/bird-ringing-batch[1]/record[1]/description[1]");
    EXPECT_EQ(record.merged_text,
              "\n  普通开头 & < 中\n<鸟> &amp; raw \n  CDATA 后行首缩进保留\n");
    EXPECT_EQ(record.source_sequence,
              (std::vector<std::string>{"plain_text", "cdata", "plain_text"}));
    EXPECT_EQ(record.merge_source_sequence, record.source_sequence);
    EXPECT_EQ(record.sources.size(), 3U);
    EXPECT_EQ(record.sources[1].text, "<鸟> &amp; raw ");
    EXPECT_EQ(record.sources[1].token_range.begin,
              xml.find("<![CDATA["));
    EXPECT_EQ(record.sources[1].token_range.end,
              xml.find("]]>", xml.find("<![CDATA[")) + 3);
    EXPECT_EQ(record.description_range.begin, xml.find("<description>"));
    EXPECT_EQ(record.description_range.end, xml.find("</description>") + 14);

    auto byte_results = processByteByByte(xml);
    ASSERT_EQ(byte_results.size(), 1U);
    expectSameRecordCore(record, byte_results.front());

    for (std::size_t chunk : {1U, 2U, 3U, 7U, 13U, 64U, 257U}) {
        auto chunked = processChunks(xml, fixedLengths(xml.size(), chunk));
        ASSERT_EQ(chunked.size(), 1U) << "chunk=" << chunk;
        expectSameRecordCore(record, chunked.front());
    }
}

TEST(MergerTest, CoversAllRequiredDescriptionShapes) {
    std::string xml = "<batch>";
    xml += "<record id=\"ONLY-CDATA\" station=\"S\"><description><![CDATA[仅CDATA 白头鹎 <x>&amp;]]></description></record>";
    xml += "<record id=\"ONLY-PLAIN\" station=\"S\"><description>仅普通文本\n  缩进 &amp; 中</description></record>";
    xml += "<record id=\"CDATA-FIRST\" station=\"S\"><description><![CDATA[开头CDATA]]>之后普通</description></record>";
    xml += "<record id=\"CDATA-LAST\" station=\"S\"><description>之前普通<![CDATA[末尾CDATA]]></description></record>";
    xml += "<record id=\"MULTI-SWITCH\" station=\"S\"><description>a<![CDATA[b]]>c<![CDATA[d]]>e</description></record>";
    xml += "<record id=\"EMPTY\" station=\"S\"><description></description></record>";
    xml += "<record id=\"INTERRUPTED\" station=\"S\"><description>文本一<!--注释--><?pi x?><inline>白头鹎</inline>文本二</description></record>";
    xml += "</batch>";

    auto whole = processWhole(xml);
    ASSERT_EQ(whole.size(), 7U);
    EXPECT_EQ(findRecord(whole, "ONLY-CDATA")->merged_text, "仅CDATA 白头鹎 <x>&amp;");
    EXPECT_EQ(findRecord(whole, "ONLY-PLAIN")->merged_text, "仅普通文本\n  缩进 & 中");
    EXPECT_EQ(findRecord(whole, "CDATA-FIRST")->merged_text, "开头CDATA之后普通");
    EXPECT_EQ(findRecord(whole, "CDATA-LAST")->merged_text, "之前普通末尾CDATA");
    EXPECT_EQ(findRecord(whole, "MULTI-SWITCH")->merged_text, "abcde");
    const RecordResult* empty = findRecord(whole, "EMPTY");
    ASSERT_NE(empty, nullptr);
    EXPECT_TRUE(empty->merged_text.empty());
    EXPECT_TRUE(empty->empty_description);
    EXPECT_EQ(empty->status, kStatusReady);
    const RecordResult* interrupted = findRecord(whole, "INTERRUPTED");
    ASSERT_NE(interrupted, nullptr);
    EXPECT_EQ(interrupted->merged_text, "文本一白头鹎文本二");
    EXPECT_EQ(interrupted->source_sequence,
              (std::vector<std::string>{"plain_text", "comment",
                                        "processing_instruction", "inline_element",
                                        "plain_text"}));
    EXPECT_EQ(interrupted->merge_source_sequence,
              (std::vector<std::string>{"plain_text", "inline_element",
                                        "plain_text"}));

    auto byte_results = processByteByByte(xml);
    ASSERT_EQ(byte_results.size(), whole.size());
    for (const RecordResult& expected : whole) {
        const RecordResult* actual = findRecord(byte_results, expected.record_id);
        ASSERT_NE(actual, nullptr);
        expectSameRecordCore(expected, *actual);
    }

    std::vector<std::size_t> weird = {5, 1, 9, 2, 17, 3, 31, 1, 8, 64};
    std::size_t sum = 0;
    for (std::size_t length : weird) sum += length;
    if (sum < xml.size()) {
        weird.push_back(xml.size() - sum);
        auto weird_results = processChunks(xml, weird);
        ASSERT_EQ(weird_results.size(), whole.size());
        for (const RecordResult& expected : whole) {
            const RecordResult* actual = findRecord(weird_results, expected.record_id);
            ASSERT_NE(actual, nullptr);
            expectSameRecordCore(expected, *actual);
        }
    }
}

TEST(MergerTest, SplitMarkersMultibyteAndCommentResolveDeterministically) {
    const std::string xml =
        "<batch><record id=\"PEND\" station=\"S\"><description>"
        "前<![CDATA[中文🐦]]>后<!--注释边界--><?pi?>结尾</description></record></batch>";

    std::vector<RecordResult> results;
    StreamMerger merger({}, [&](const RecordResult& r) { results.push_back(r); });
    std::vector<std::string> pending_ids;
    std::vector<std::size_t> cuts;
    auto add_cut = [&](std::size_t position) {
        if (position > 0 && position < xml.size()) cuts.push_back(position);
    };
    std::size_t cdata_open = xml.find("<![CDATA[");
    std::size_t emoji = xml.find("🐦");
    std::size_t cdata_close = xml.find("]]>", cdata_open);
    std::size_t comment_open = xml.find("<!--");
    std::size_t comment_close = xml.find("-->", comment_open);
    add_cut(cdata_open + 3);
    add_cut(cdata_open + 9);
    add_cut(emoji + 1);
    add_cut(emoji + std::string("🐦").size());
    add_cut(cdata_close + 1);
    add_cut(cdata_close + 2);
    add_cut(cdata_close + 3);
    add_cut(comment_open + 2);
    add_cut(comment_open + 4);
    add_cut(comment_close + 1);
    add_cut(comment_close + 3);
    cuts.push_back(xml.size());
    std::sort(cuts.begin(), cuts.end());
    cuts.erase(std::unique(cuts.begin(), cuts.end()), cuts.end());

    std::size_t offset = 0;
    for (std::size_t cut : cuts) {
        merger.feed(reinterpret_cast<const std::uint8_t*>(xml.data() + offset),
                    cut - offset);
        offset = cut;
        auto pending = merger.pendingFragments();
        for (const PendingFragment& fragment : pending) pending_ids.push_back(fragment.id);
    }
    ASSERT_EQ(offset, xml.size());
    merger.finish();
    ASSERT_EQ(results.size(), 1U);
    EXPECT_EQ(results.front().merged_text, "前中文🐦后结尾");
    ASSERT_FALSE(pending_ids.empty());
    for (const std::string& id : pending_ids) {
        EXPECT_NE(std::find(results.front().resolved_pending_ids.begin(),
                            results.front().resolved_pending_ids.end(), id),
                  results.front().resolved_pending_ids.end())
            << "pending id not resolved: " << id;
    }

    auto whole = processWhole(xml);
    expectSameRecordCore(whole.front(), results.front());
}

TEST(MergerTest, FaultsAreIsolatedToTheirRecords) {
    const std::string mismatch_xml =
        "<batch>"
        "<record id=\"OK-1\" station=\"S1\"><description>合法一 白头鹎</description></record>"
        "<record id=\"BAD-MISMATCH\" station=\"S2\"><description>前文</wrong>后文</description></record>"
        "<record id=\"OK-2\" station=\"S1\"><description><![CDATA[合法二 珠颈斑鸠]]></description></record>"
        "</batch>";

    auto results = processByteByByte(mismatch_xml);
    ASSERT_EQ(results.size(), 3U);
    EXPECT_EQ(results[0].record_id, "OK-1");
    EXPECT_EQ(results[0].status, kStatusReady);
    EXPECT_EQ(results[0].merged_text, "合法一 白头鹎");
    EXPECT_EQ(results[1].record_id, "BAD-MISMATCH");
    EXPECT_EQ(results[1].status, kStatusReject);
    EXPECT_EQ(results[1].reason_code, "E_END_TAG_MISMATCH");
    EXPECT_EQ(results[2].record_id, "OK-2");
    EXPECT_EQ(results[2].status, kStatusReady);
    EXPECT_EQ(results[2].merged_text, "合法二 珠颈斑鸠");
    EXPECT_EQ(results[2].path, "/batch/record[3]/description");

    const std::string cdata_fault_xml =
        "<batch>"
        "<record id=\"OK-A\"><description>before</description></record>"
        "<record id=\"BAD-CDATA\"><description>x<![CDATA[raw no close</description></record>"
        "<record id=\"OK-B\"><description>after</description></record>"
        "</batch>";
    ParserOptions recovery_options;
    recovery_options.recover_malformed = true;
    auto cdata_results = processChunks(cdata_fault_xml,
                                      fixedLengths(cdata_fault_xml.size(), 3),
                                      recovery_options);
    ASSERT_EQ(cdata_results.size(), 3U);
    EXPECT_EQ(cdata_results[0].status, kStatusReady);
    EXPECT_EQ(cdata_results[1].status, kStatusResend);
    EXPECT_EQ(cdata_results[1].reason_code, "E_CDATA_UNCLOSED");
    EXPECT_EQ(cdata_results[2].status, kStatusReady);
    EXPECT_EQ(cdata_results[2].merged_text, "after");
    EXPECT_EQ(cdata_results[2].path, "/batch/record[3]/description");

    const std::string tail_xml =
        "<batch><record id=\"TAIL\" station=\"S\"><description>截断 中华攀雀";
    auto tail = processWhole(tail_xml);
    ASSERT_EQ(tail.size(), 1U);
    EXPECT_EQ(tail.front().status, kStatusIncomplete);
    EXPECT_EQ(tail.front().verdict, kVerdictUnconverged);
    EXPECT_TRUE(tail.front().tail_truncated);
}

TEST(MergerTest, ContentAdjudicationCategories) {
    const std::string pending_xml =
        "<batch><record id=\"P\" station=\"S\"><description>记录含【待补】照片</description></record></batch>";
    auto pending = processWhole(pending_xml);
    ASSERT_EQ(pending.size(), 1U);
    EXPECT_EQ(pending.front().status, kStatusResend);
    EXPECT_EQ(pending.front().reason_code, "E_DESCRIPTION_PENDING_MARKER");

    std::string control_xml =
        "<batch><record id=\"C\" station=\"S\"><description>bad";
    control_xml.push_back('\x01');
    control_xml += "</description></record></batch>";
    auto control = processWhole(control_xml);
    ASSERT_EQ(control.size(), 1U);
    EXPECT_EQ(control.front().status, kStatusReject);
    EXPECT_EQ(control.front().reason_code, "E_ILLEGAL_XML_CHARACTER");
}
