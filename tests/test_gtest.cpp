#include "energyledger/model.hpp"

#include <gtest/gtest.h>

using namespace energyledger;

TEST(DecimalTest, ExactMultiplicationAndComparison) {
  Decimal delta = DecimalSubtract(ParseDecimal("1200.250"), ParseDecimal("1200"));
  Decimal energy = DecimalMultiply(delta, ParseDecimal("4"));
  EXPECT_TRUE(DecimalEquals(delta, ParseDecimal("0.250")));
  EXPECT_TRUE(DecimalEquals(energy, ParseDecimal("1.000")));
  EXPECT_GT(DecimalCompare(ParseDecimal("10.00"), ParseDecimal("9.99")), 0);
  EXPECT_FALSE(ParseDecimal("nan").finite);
}

TEST(UtilityTest, ReportsPeakRss) {
  EXPECT_GT(ReadPeakRssKib(), 0ULL);
  EXPECT_EQ(JsonEscape("a\"b\\c\n"), "a\\\"b\\\\c\\n");
}

TEST(ModelTest, StandardCategoriesAreDeclared) {
  Ledger ledger;
  EXPECT_EQ(ledger.levels.size(), 0U);
  AnalysisOptions options;
  EXPECT_TRUE(options.levels.empty());
}
