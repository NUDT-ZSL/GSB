#include <gtest/gtest.h>

#include <string>

#include "chessstream/protocol.hpp"

using namespace chessstream;

TEST(Protocol, Crc32KnownVector) {
  EXPECT_EQ(crc32(std::string("123456789")), 0xCBF43926u);
}

TEST(Protocol, StrictUtf8AcceptsChinese) {
  const std::string chinese = "炮二平五（\"当头炮\"）";
  EXPECT_TRUE(isValidUtf8(chinese));
  EXPECT_TRUE(isValidUtf8("马8进7"));
}

TEST(Protocol, StrictUtf8RejectsBrokenSequences) {
  EXPECT_FALSE(isValidUtf8(std::string("\xff", 1)));
  EXPECT_FALSE(isValidUtf8(std::string("\xe4\xb8", 2)));
  EXPECT_FALSE(isValidUtf8(std::string("\xc0\xaf", 2)));
  EXPECT_FALSE(isValidUtf8(std::string("\xed\xa0\x80", 3)));
  EXPECT_FALSE(isValidUtf8(std::string("\xf4\x90\x80\x80", 4)));
}

TEST(Protocol, UnescapeQuotesBackslashAndDelimiter) {
  std::string out;
  ASSERT_TRUE(unescapeField("炮二平五（\\\"将军\\\"）", out));
  EXPECT_EQ(out, "炮二平五（\"将军\"）");
  ASSERT_TRUE(unescapeField("a\\\\b\\|c", out));
  EXPECT_EQ(out, "a\\b|c");
  ASSERT_TRUE(unescapeField("line\\nnext\\ttab", out));
  EXPECT_EQ(out, "line\nnext\ttab");
}

TEST(Protocol, UnescapeRejectsIllegalAndTrailing) {
  std::string out;
  EXPECT_FALSE(unescapeField("bad\\q escape", out));
  EXPECT_FALSE(unescapeField("trailing\\", out));
}

TEST(Protocol, SplitFieldsHonorsEscapedDelimiter) {
  std::vector<std::string> fields =
      splitFields("N|1|POS|move\\|name|+0.3|abcdef01");
  ASSERT_EQ(fields.size(), 6u);
  EXPECT_EQ(fields[0], "N");
  EXPECT_EQ(fields[3], "move\\|name");
  std::string unescaped;
  ASSERT_TRUE(unescapeField(fields[3], unescaped));
  EXPECT_EQ(unescaped, "move|name");

  std::vector<std::string> raw = splitFields("BR|b1|ROOT|0|+0.1");
  ASSERT_EQ(raw.size(), 5u);
  EXPECT_EQ(raw[2], "ROOT");
}

TEST(Protocol, EvalGrammar) {
  EXPECT_TRUE(isValidEval("+0.32"));
  EXPECT_TRUE(isValidEval("-1.05"));
  EXPECT_TRUE(isValidEval("0.00"));
  EXPECT_TRUE(isValidEval("M7"));
  EXPECT_TRUE(isValidEval("-M3"));
  EXPECT_FALSE(isValidEval("abc"));
  EXPECT_FALSE(isValidEval("+x9"));
  EXPECT_FALSE(isValidEval("1.2.3"));
  EXPECT_FALSE(isValidEval(""));
}

TEST(Protocol, IdCharacterSets) {
  EXPECT_TRUE(isValidBranchId("b000123"));
  EXPECT_TRUE(isValidBranchId("ROOT"));
  EXPECT_FALSE(isValidBranchId("b!bad id"));
  EXPECT_FALSE(isValidBranchId(""));
  EXPECT_TRUE(isValidPositionId("P000001-N03-0a1b2c3d"));
  EXPECT_TRUE(isValidPositionId("rnbakabnr/9/1c5c1"));
  EXPECT_FALSE(isValidPositionId("bad id!"));
}

TEST(Protocol, Hex8AndJsonEscape) {
  std::uint32_t value = 0;
  EXPECT_TRUE(parseHex8("deadbeef", value));
  EXPECT_EQ(value, 0xDEADBEEFu);
  EXPECT_FALSE(parseHex8("zzzzzzzz", value));
  EXPECT_EQ(jsonEscape("a\"b\\c\n"), "a\\\"b\\\\c\\n");
}
