#include "gtest/gtest.h"

#include <algorithm>
#include "birdstream/parser.hpp"
#include "birdstream/protocol.hpp"
#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

FeedResult parseAll(const std::string& bytes) {
  FeedResult result;
  CollectingSink sink;
  StreamParser parser([&](const CallRecord& record) { sink(record); });
  parser.feed(bytes);
  parser.finish();
  result.records = std::move(sink.records);
  result.stats = parser.stats();
  return result;
}

std::string paramLine(const std::string& id, const std::string& name,
                      const std::string& value) {
  std::string unescaped;
  unescapePayload(value, unescaped);
  char crc[8];
  std::snprintf(crc, sizeof(crc), "%04x",
                crc16Ccitt(unescaped.data(), unescaped.size()));
  return "P|" + id + "|" + name + "|" + crc + "|" + value + "\n";
}

}  // namespace

TEST(Protocol, Crc16KnownVector) {
  EXPECT_EQ(crc16Ccitt("123456789", 9), 0x29B1);
}

TEST(Protocol, UnescapeRoundTrip) {
  std::string out;
  ASSERT_TRUE(unescapePayload("a\\nb\\tc\\\"d\\\\e\\|f", out));
  EXPECT_EQ(out, "a\nb\tc\"d\\e|f");
  EXPECT_FALSE(unescapePayload("bad\\q", out));
  EXPECT_FALSE(unescapePayload("trailing\\", out));
}

TEST(Protocol, Utf8Strict) {
  std::string valid = "黑脸琵鹭";
  EXPECT_TRUE(isValidUtf8(valid.data(), valid.size()));
  std::string truncated = valid.substr(0, valid.size() - 1);
  EXPECT_FALSE(isValidUtf8(truncated.data(), truncated.size()));
  const char overlong[] = {static_cast<char>(0xC0), static_cast<char>(0xAF)};
  EXPECT_FALSE(isValidUtf8(overlong, 2));
}

TEST(Parser, SingleFragmentWritableCall) {
  std::string stream = "BEGIN|C1\n";
  stream += paramLine("C1", "species", "黑脸琵鹭");
  stream += paramLine("C1", "clip_id", "CLIP-1");
  stream += paramLine("C1", "confidence", "0.93");
  stream += paramLine("C1", "station", "S01");
  stream += paramLine("C1", "note", "单行备注");
  stream += "END|C1\n";
  FeedResult result = parseAll(stream);
  ASSERT_EQ(result.records.size(), 1u);
  const CallRecord& record = result.records[0];
  EXPECT_EQ(record.state, CallState::Completed);
  EXPECT_EQ(record.verdict, Verdict::Writable);
  EXPECT_EQ(record.params.at("species"), "黑脸琵鹭");
  EXPECT_EQ(record.fragments.size(), 5u);
  EXPECT_EQ(record.fragments[0].byteBegin, stream.find("P|C1|species"));
}

TEST(Parser, TruncatedCallNeverWritable) {
  std::string stream = "BEGIN|C2\n";
  stream += paramLine("C2", "species", "白头鹤");
  stream += paramLine("C2", "note", "缺结束标记且无换行");
  FeedResult result = parseAll(stream);
  ASSERT_EQ(result.records.size(), 1u);
  EXPECT_EQ(result.records[0].state, CallState::Truncated);
  EXPECT_EQ(result.records[0].verdict, Verdict::Resend);
  EXPECT_EQ(result.records[0].reason, ResendReason::Truncated);
  EXPECT_EQ(result.stats.writableCalls, 0u);
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
}

TEST(Parser, EmptyAndCancelOnlyCalls) {
  FeedResult result = parseAll("BEGIN|C3\nEND|C3\nBEGIN|C4\nCANCEL|C4\n");
  ASSERT_EQ(result.records.size(), 2u);
  EXPECT_EQ(result.records[0].state, CallState::Empty);
  EXPECT_EQ(result.records[0].verdict, Verdict::Resend);
  EXPECT_EQ(result.records[1].state, CallState::Cancelled);
  EXPECT_EQ(result.records[1].verdict, Verdict::Cancelled);
}

TEST(Parser, ImmediateCancelConvergesOnce) {
  FeedResult result = parseAll(
      "BEGIN|C5\nCANCEL|C5\nCANCEL|C5\nBEGIN|C6\nEND|C6\n");
  // C5 收束一次；第二个 CANCEL 成为孤立控制帧；C6 空调用独立收束。
  auto c5 = std::find_if(result.records.begin(), result.records.end(),
                         [](const CallRecord& r) { return r.callId == "C5"; });
  ASSERT_NE(c5, result.records.end());
  EXPECT_EQ(c5->state, CallState::Cancelled);
  EXPECT_EQ(c5->fragmentCount, 0u);
  EXPECT_EQ(result.stats.orphanFragments, 1u);
  EXPECT_EQ(result.stats.cancelledCalls, 1u);
}

TEST(Parser, MissingParamResend) {
  std::string stream = "BEGIN|C7\n";
  stream += paramLine("C7", "species", "黑嘴鸥");
  stream += "END|C7\n";
  FeedResult result = parseAll(stream);
  EXPECT_EQ(result.records[0].verdict, Verdict::Resend);
  EXPECT_EQ(result.records[0].reason, ResendReason::MissingParam);
  std::vector<std::string> expected = {"clip_id", "confidence", "station",
                                       "note"};
  std::sort(expected.begin(), expected.end());
  std::vector<std::string> got = result.records[0].missingParams;
  std::sort(got.begin(), got.end());
  EXPECT_EQ(got, expected);
}

TEST(Parser, MalformedCrcAndBadEscape) {
  std::string stream = "BEGIN|C8\n";
  stream += paramLine("C8", "species", "遗鸥");
  stream += "P|C8|note|0000|坏校验\n";
  stream += "P|C8|clip_id|abcd|坏转义\\q\n";
  stream += "END|C8\n";
  FeedResult result = parseAll(stream);
  EXPECT_EQ(result.records[0].verdict, Verdict::Resend);
  EXPECT_EQ(result.records[0].reason, ResendReason::MalformedFragment);
  EXPECT_EQ(result.records[0].malformedCount, 2u);
}

TEST(Parser, DuplicateBeginRejectedAndReuseAfterClose) {
  std::string stream = "BEGIN|C9\n";
  stream += paramLine("C9", "species", "黄嘴白鹭");
  stream += "BEGIN|C9\n";
  stream += "END|C9\n";
  stream += "BEGIN|C9\n";
  stream += paramLine("C9", "species", "小青脚鹬");
  stream += "CANCEL|C9\n";
  FeedResult result = parseAll(stream);
  ASSERT_EQ(result.records.size(), 2u);
  EXPECT_EQ(result.stats.duplicateBegin, 1u);
  EXPECT_EQ(result.records[0].seq, 0u);
  EXPECT_EQ(result.records[1].seq, 1u);
  EXPECT_EQ(result.records[1].state, CallState::Cancelled);
}

TEST(Parser, GarbledBlockDoesNotAffectNeighbors) {
  std::string stream = "BEGIN|CA\n";
  stream += paramLine("CA", "species", "卷羽鹈鹕");
  stream += "###garbled###\nno-delimiter-line\n";
  stream += "END|CA\n";
  FeedResult result = parseAll(stream);
  ASSERT_EQ(result.records.size(), 1u);
  EXPECT_EQ(result.records[0].callId, "CA");
  EXPECT_EQ(result.records[0].verdict, Verdict::Resend);  // 仅因缺参数
  EXPECT_EQ(result.stats.malformedControl, 2u);
  EXPECT_EQ(result.records[0].malformedCount, 0u);
}

TEST(Parser, MultilineNoteAndEscapedQuote) {
  std::string rawNote = "第一行\\n第二行带\\\"引号\\\"\\t末行";
  std::string stream = "BEGIN|CB\n";
  stream += paramLine("CB", "note", rawNote);
  std::string unescaped;
  ASSERT_TRUE(unescapePayload(rawNote, unescaped));
  stream += paramLine("CB", "species", "斑尾塍鹬");
  stream += paramLine("CB", "clip_id", "CLIP-B");
  stream += paramLine("CB", "confidence", "0.77");
  stream += paramLine("CB", "station", "S02");
  stream += "END|CB\n";
  FeedResult result = parseAll(stream);
  ASSERT_EQ(result.records[0].verdict, Verdict::Writable);
  EXPECT_EQ(result.records[0].params.at("note"),
            "第一行\n第二行带\"引号\"\t末行");
  EXPECT_NE(result.records[0].params.at("note").find('\n'), std::string::npos);
}
