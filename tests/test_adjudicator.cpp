#include "ldf/adjudicator.hpp"

#include <gtest/gtest.h>

#include <string>
#include <vector>

namespace {

using ldf::AdjudicationResult;
using ldf::CallRecord;
using ldf::ChunkInfo;
using ldf::StreamAdjudicator;

std::string tsv(std::initializer_list<std::string> fields) {
  std::string result;
  for (const std::string& field : fields) {
    if (!result.empty()) result.push_back('\t');
    result += field;
  }
  return result;
}

std::string with_newlines(const std::vector<std::string>& lines) {
  std::string stream;
  for (const std::string& line : lines) {
    stream += line;
    stream.push_back('\n');
  }
  return stream;
}

AdjudicationResult run_whole(const std::string& stream) {
  StreamAdjudicator adjudicator;
  const ChunkInfo chunk{0, 0, static_cast<std::int64_t>(stream.size())};
  adjudicator.feed(stream, chunk);
  return adjudicator.finish();
}

AdjudicationResult run_byte_by_byte(const std::string& stream) {
  StreamAdjudicator adjudicator;
  for (std::int64_t offset = 0; offset < static_cast<std::int64_t>(stream.size()); ++offset) {
    const char byte = stream[static_cast<std::size_t>(offset)];
    const ChunkInfo chunk{offset, offset, offset + 1};
    adjudicator.feed(std::string_view(&byte, 1), chunk);
  }
  return adjudicator.finish();
}

AdjudicationResult run_at_cuts(const std::string& stream, const std::vector<std::int64_t>& cuts) {
  StreamAdjudicator adjudicator;
  std::int64_t start = 0;
  int index = 0;
  for (std::int64_t cut : cuts) {
    if (cut <= start || cut > static_cast<std::int64_t>(stream.size())) continue;
    const ChunkInfo chunk{index++, start, cut};
    adjudicator.feed(std::string_view(stream.data() + start, static_cast<std::size_t>(cut - start)),
                     chunk);
    start = cut;
  }
  if (start < static_cast<std::int64_t>(stream.size())) {
    const ChunkInfo chunk{index, start, static_cast<std::int64_t>(stream.size())};
    adjudicator.feed(std::string_view(stream.data() + start,
                                     static_cast<std::size_t>(stream.size() - start)),
                     chunk);
  }
  return adjudicator.finish();
}

const CallRecord* find_call(const AdjudicationResult& result, const std::string& id) {
  for (const CallRecord& call : result.calls) {
    if (call.call_id == id) return &call;
  }
  return nullptr;
}

std::string basic_stream() {
  const std::string p2_wire =
      "\"{\\\"ratio\\\":\\\"1:2\\\",\\\"name\\\":\\\"\\u8349\\u8393\\\"}\"";
  return with_newlines({
      tsv({"LDF/1", "1", "unit-basic"}),
      tsv({"FILL", "F-1", "padding", "~~~~~~~~"}),
      tsv({"HB", "H-1", "1765400000", "arrived"}),
      tsv({"CALL", "BEGIN", "A1", "RCP-1", "FD-01", "pre_freeze", "1"}),
      tsv({"PARAM", "A1", "P1", "product_name", "u8", "草莓"}),
      tsv({"PARAM", "A1", "P2", "care_solution", "json-string", p2_wire}),
      tsv({"PARAM", "A1", "P3", "tp_ladder", "numbers", "-1.0:0.1,2.0:0.2"}),
      tsv({"CMD", "A1", "1", "PIPETTE", "care_dose", "json",
           R"({"volume_ml":1.0,"fluid":"草莓"})"}),
      tsv({"CMD", "A1", "2", "HEAT", "shelf", "json", R"({"setpoint_c":-10.0})"}),
      tsv({"CALL", "END", "A1"}),
  });
}

TEST(AdjudicatorTest, WholeAndByteReassembleChineseEscapesAndCommands) {
  const std::string stream = basic_stream();
  const AdjudicationResult whole = run_whole(stream);
  const AdjudicationResult bytes = run_byte_by_byte(stream);

  ASSERT_EQ(whole.calls.size(), 1U);
  ASSERT_EQ(bytes.calls.size(), 1U);
  const CallRecord& expected = whole.calls.front();
  const CallRecord& actual = bytes.calls.front();

  EXPECT_EQ(actual.state_after, "closed_delivered");
  EXPECT_EQ(actual.terminal_kind, "closed_delivered");
  EXPECT_EQ(actual.parameters.size(), 3U);
  EXPECT_EQ(actual.parameters[0].value, "草莓");
  EXPECT_EQ(actual.parameters[1].value, R"({"ratio":"1:2","name":"草莓"})");
  EXPECT_EQ(actual.parameters[2].value, "-1.0:0.1,2.0:0.2");
  EXPECT_EQ(actual.commands.size(), 2U);
  EXPECT_TRUE(actual.commands[0].dispatched);
  EXPECT_TRUE(actual.commands[1].dispatched);
  ASSERT_EQ(bytes.dispatch.size(), 2U);
  EXPECT_EQ(bytes.dispatch[0].command_id, "A1#CMD#1");
  EXPECT_EQ(bytes.dispatch[1].command_id, "A1#CMD#2");
  EXPECT_EQ(bytes.dispatch[0].order, 1);
  EXPECT_EQ(bytes.dispatch[1].order, 2);

  const std::vector<std::int64_t> cuts = {1, 2, 7, 31, 73, 120, 180, 240, 300,
                                          static_cast<std::int64_t>(stream.size()) - 1};
  const AdjudicationResult cut = run_at_cuts(stream, cuts);
  ASSERT_EQ(cut.calls.size(), 1U);
  EXPECT_EQ(cut.calls.front().parameters[1].value, expected.parameters[1].value);
  EXPECT_EQ(cut.dispatch.size(), 2U);
  EXPECT_EQ(cut.dispatch[0].payload, bytes.dispatch[0].payload);
}

TEST(AdjudicatorTest, DispatchOrderFollowsCallCloseOrder) {
  const std::string stream = with_newlines({
      tsv({"LDF/1", "1", "order"}),
      tsv({"CALL", "BEGIN", "A", "RCP-A", "FD-01", "pre_freeze", "1"}),
      tsv({"CMD", "A", "1", "PIPETTE", "care_dose", "json", R"({"v":1})"}),
      tsv({"CALL", "BEGIN", "B", "RCP-B", "FD-02", "sublimation", "2"}),
      tsv({"CMD", "B", "1", "VAC", "chamber", "json", R"({"p":0.1})"}),
      tsv({"CALL", "END", "B"}),
      tsv({"CMD", "A", "2", "HEAT", "shelf", "json", R"({"t":-20})"}),
      tsv({"CALL", "END", "A"}),
  });

  const AdjudicationResult result = run_whole(stream);
  ASSERT_EQ(result.dispatch.size(), 3U);
  EXPECT_EQ(result.dispatch[0].call_id, "B");
  EXPECT_EQ(result.dispatch[0].command_id, "B#CMD#1");
  EXPECT_EQ(result.dispatch[1].call_id, "A");
  EXPECT_EQ(result.dispatch[1].command_id, "A#CMD#1");
  EXPECT_EQ(result.dispatch[2].call_id, "A");
  EXPECT_EQ(result.dispatch[2].command_id, "A#CMD#2");
  EXPECT_EQ(result.dispatch[1].call_close_offset, result.dispatch[2].call_close_offset);
}

TEST(AdjudicatorTest, SameChunkCloseAndErrorKeepsClosedCallImmutable) {
  const std::string stream = with_newlines({
      tsv({"LDF/1", "1", "collision"}),
      tsv({"CALL", "BEGIN", "CLOSE", "RCP-1", "FD-01", "sublimation", "1"}),
      tsv({"PARAM", "CLOSE", "P1", "product_name", "u8", "冻干草莓脆"}),
      tsv({"CMD", "CLOSE", "1", "HEAT", "shelf", "json",
           R"({"setpoint_c":-25.0,"hold_min":120})"}),
      tsv({"CALL", "END", "CLOSE"}),
      tsv({"CALL", "BEGIN", "OPEN", "RCP-2", "FD-02", "shelf_warming", "2"}),
      tsv({"PARAM", "OPEN", "P1", "product_name", "u8", "搁板升温试品"}),
      tsv({"ERR", "LDF-E-9001", "FRAME_BOUNDARY_COLLISION", "OPEN",
           "错误帧与闭合标记被同一突发块携带"}),
      tsv({"PARAM", "OPEN", "P2", "after", "u8", "同块错误之后"}),
  });

  const AdjudicationResult result = run_whole(stream);
  const CallRecord* close = find_call(result, "CLOSE");
  const CallRecord* open = find_call(result, "OPEN");
  ASSERT_NE(close, nullptr);
  ASSERT_NE(open, nullptr);

  EXPECT_EQ(close->state_after, "closed_delivered");
  EXPECT_EQ(close->terminal_kind, "closed_delivered");
  EXPECT_EQ(close->commands.size(), 1U);
  EXPECT_TRUE(close->commands.front().dispatched);
  EXPECT_EQ(close->rejected_fragment_count, 0);
  EXPECT_TRUE(close->rejected_ranges.empty());
  ASSERT_EQ(result.dispatch.size(), 1U);
  EXPECT_EQ(result.dispatch.front().call_id, "CLOSE");

  EXPECT_EQ(open->state_after, "rejected_error_cutoff");
  EXPECT_EQ(open->terminal_kind, "error_rejected");
  ASSERT_TRUE(open->rejection.has_value());
  EXPECT_EQ(open->rejection->code, "LDF-E-9001");
  EXPECT_EQ(open->rejection->target_call_id, "OPEN");
  EXPECT_EQ(open->parameters.size(), 1U);
  EXPECT_EQ(open->rejected_fragment_count, 1);
  ASSERT_EQ(open->rejected_ranges.size(), 1U);
  ASSERT_EQ(result.rejected.size(), 1U);
  EXPECT_EQ(result.rejected.front().record_type, "PARAM");
  EXPECT_EQ(result.rejected.front().call_id, "OPEN");
  EXPECT_EQ(result.rejected.front().reason,
            "fragment_arrived_after_error_effective_point");
  EXPECT_EQ(result.counts.closed_delivered, 1);
  EXPECT_EQ(result.counts.error_rejected, 1);
}

TEST(AdjudicatorTest, ErrorCutoffRejectsLaterRecordsAndCreatesAccounts) {
  const std::string stream = with_newlines({
      tsv({"LDF/1", "1", "early-error"}),
      tsv({"CALL", "BEGIN", "EARLY", "RCP-E", "FD-01", "shelf_warming", "1"}),
      tsv({"CMD", "EARLY", "1", "HEAT", "shelf", "json", R"({"setpoint_c":42.0})"}),
      tsv({"ERR", "LDF-E-9002", "ERROR_BEFORE_FIRST_CLOSE", "EARLY", "首个闭合前错误"}),
      tsv({"PARAM", "EARLY", "P3", "residual", "u8", "错误后残片"}),
      tsv({"PARAM", "LDF-X1", "P1", "product_name", "u8", "无主残片"}),
  });

  const AdjudicationResult whole = run_whole(stream);
  const AdjudicationResult bytes = run_byte_by_byte(stream);
  ASSERT_EQ(whole.calls.size(), 2U);
  ASSERT_EQ(bytes.calls.size(), 2U);

  const CallRecord* early = find_call(whole, "EARLY");
  const CallRecord* x1 = find_call(whole, "LDF-X1");
  ASSERT_NE(early, nullptr);
  ASSERT_NE(x1, nullptr);
  EXPECT_EQ(early->state_after, "rejected_error_cutoff");
  EXPECT_FALSE(early->commands.front().dispatched);
  EXPECT_EQ(early->rejected_fragment_count, 1);
  EXPECT_EQ(x1->state_before, "not_admitted");
  EXPECT_EQ(x1->state_after, "rejected_after_error");
  EXPECT_EQ(x1->terminal_kind, "post_error_rejected");
  EXPECT_EQ(whole.rejected.size(), 2U);
  EXPECT_EQ(whole.dispatch.size(), 0U);
  EXPECT_EQ(whole.counts.post_error_rejected, 1);
  EXPECT_EQ(bytes.rejected.size(), 2U);
  EXPECT_EQ(bytes.calls.at(1).terminal_kind, "post_error_rejected");
}

TEST(AdjudicatorTest, TruncatedJsonEscapeAtEofIsConvergedAsIncomplete) {
  const std::string prefix = with_newlines({
      tsv({"LDF/1", "1", "truncated"}),
      tsv({"CALL", "BEGIN", "TAIL", "RCP-T", "FD-01", "shelf_warming", "1"}),
      tsv({"PARAM", "TAIL", "P1", "product_name", "u8", "搁板升温"}),
      tsv({"CMD", "TAIL", "1", "HEAT", "shelf", "json",
           R"({"setpoint_c":38.0,"hold_min":45})"}),
  });
  const std::string partial =
      tsv({"PARAM", "TAIL", "P2", "care_solution", "json-string",
           R"("{\"ratio\":\"2:5\",\"fluid\":\"\u62a4\u7406\u6db2\u914d\u6bd4\"\u6)"});
  const std::string stream = prefix + partial;

  const AdjudicationResult result = run_whole(stream);
  const CallRecord* tail = find_call(result, "TAIL");
  ASSERT_NE(tail, nullptr);
  EXPECT_TRUE(result.tail.present);
  EXPECT_EQ(result.tail.truncation_kind, "json_escape_sequence");
  EXPECT_EQ(result.tail.call_id, "TAIL");
  EXPECT_EQ(tail->state_after, "incomplete_tail");
  EXPECT_EQ(tail->terminal_kind, "eof_incomplete");
  EXPECT_TRUE(tail->tail_truncated);
  EXPECT_EQ(tail->parameters.size(), 1U);
  EXPECT_EQ(tail->commands.size(), 1U);
  EXPECT_FALSE(tail->commands.front().dispatched);
  EXPECT_TRUE(result.rejected.empty());
  EXPECT_EQ(result.dispatch.size(), 0U);
  EXPECT_EQ(result.counts.eof_incomplete, 1);

  const AdjudicationResult bytes = run_byte_by_byte(stream);
  const CallRecord* byte_tail = find_call(bytes, "TAIL");
  ASSERT_NE(byte_tail, nullptr);
  EXPECT_EQ(byte_tail->terminal_kind, "eof_incomplete");
  EXPECT_EQ(bytes.tail.truncation_kind, "json_escape_sequence");
}

}  // namespace
