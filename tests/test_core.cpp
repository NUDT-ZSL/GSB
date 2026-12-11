#include "fish_review/model.hpp"

#include <filesystem>
#include <fstream>
#include <gtest/gtest.h>
#include <string>

namespace {

namespace fs = std::filesystem;

class TempLedger {
  public:
    explicit TempLedger(const std::string& content) {
        directory_ = fs::temp_directory_path() /
                     ("fish_review_test_" +
                      std::to_string(reinterpret_cast<std::uintptr_t>(this)));
        fs::create_directories(directory_);
        path_ = directory_ / "ledger.txt";
        std::ofstream stream(path_);
        stream << content;
    }

    ~TempLedger() {
        std::error_code error;
        fs::remove_all(directory_, error);
    }

    const fs::path& path() const { return path_; }

  private:
    fs::path directory_;
    fs::path path_;
};

fish::ReviewResult review(const TempLedger& ledger, int threads = 2) {
    fish::ReviewOptions options;
    options.input_path = ledger.path().parent_path().string();
    options.ledger_path = ledger.path().string();
    options.threads = threads;
    options.skip_outputs = true;
    return fish::run_review(options);
}

}  // namespace

TEST(FishReview, ParsesDelimitedRows) {
    std::string_view line = "F1,P01,T01,7,120,40,3.5,1,1,0,1";
    fish::ParsedRow row;
    ASSERT_TRUE(fish::parse_row(line.data(), line.data() + line.size(), ',',
                                row));
    EXPECT_EQ(row.fish_id, "F1");
    EXPECT_EQ(row.pool_id, "P01");
    EXPECT_EQ(row.slot_id, "T01");
    EXPECT_EQ(row.segment_no, 7);
    EXPECT_DOUBLE_EQ(row.speed, 3.5);
    EXPECT_TRUE(row.valid_mask);
    EXPECT_EQ(row.tail_padding, 0);
    EXPECT_EQ(row.completeness, "1");
}

TEST(FishReview, ClassifiesCompletenessMarkers) {
    EXPECT_EQ(fish::classify_marker("1"), fish::MarkerState::Valid);
    EXPECT_EQ(fish::classify_marker("0"), fish::MarkerState::Missing);
    EXPECT_EQ(fish::classify_marker("NA"), fish::MarkerState::Missing);
    EXPECT_EQ(fish::classify_marker("2"),
              fish::MarkerState::Contradictory);
    EXPECT_EQ(fish::classify_marker("9"),
              fish::MarkerState::Contradictory);
}

TEST(FishReview, KeepsZeroAndSingleFish) {
    TempLedger ledger(
        "F1 P01 T01 1 100 10 1 1 1 0 1\n"
        "F1 P01 T01 2 100 0 0 0 1 0 1\n"
        "F2 P01 T01 1 100 0 0 0 1 0 1\n"
        "F3 P01 T01 1 100 10 1 1 1 0 1\n");
    const fish::ReviewResult result = review(ledger);
    ASSERT_EQ(result.cells.size(), 1U);
    EXPECT_EQ(result.cells[0].canonical.total_fish, 3U);
    EXPECT_EQ(result.cells[0].canonical.active_fish, 2U);
    EXPECT_EQ(result.cells[0].zero_active_fish, 1U);
    EXPECT_EQ(result.cells[0].single_segment_fish, 2U);
}

TEST(FishReview, DeduplicatesSegmentsAndCrossPoolFish) {
    TempLedger ledger(
        "SAME P01 T01 1 100 10 1 1 1 0 1\n"
        "SAME P01 T01 1 100 10 1 1 1 0 1\n"
        "SAME P01 T01 2 100 0 0 0 1 0 1\n"
        "SAME P02 T01 1 100 10 1 1 1 0 1\n");
    const fish::ReviewResult result = review(ledger);
    ASSERT_EQ(result.cells.size(), 2U);
    EXPECT_EQ(result.cells[0].canonical.total_fish, 1U);
    EXPECT_EQ(result.cells[1].canonical.total_fish, 1U);
    EXPECT_EQ(result.cells[0].duplicate_rows, 1U);
    EXPECT_EQ(result.cells[0].canonical.active_fish, 1U);
    EXPECT_EQ(result.cells[1].canonical.active_fish, 1U);
}

TEST(FishReview, InvalidMaskPaddingAndBadMarkerDoNotContribute) {
    TempLedger ledger(
        "F1 P01 T01 1 100 10 1 1 0 0 1\n"
        "F1 P01 T01 2 100 10 1 1 1 5 1\n"
        "F1 P01 T01 3 100 10 1 1 1 0 NA\n"
        "F1 P01 T01 4 100 0 0 0 1 0 1\n"
        "F2 P01 T01 1 100 0 0 0 1 0 1\n");
    const fish::ReviewResult result = review(ledger);
    ASSERT_EQ(result.cells.size(), 1U);
    EXPECT_EQ(result.cells[0].canonical.total_fish, 2U);
    EXPECT_EQ(result.cells[0].canonical.active_fish, 0U);
    EXPECT_FALSE(result.cells[0].admissible);
    EXPECT_EQ(result.cells[0].bad_segments.size(), 1U);
}

TEST(FishReview, MissingSlotFromDimensionIsExplicit) {
    TempLedger ledger("F1 P01 T01 1 100 10 1 1 1 0 1\n");
    const fs::path dimensions = ledger.path().parent_path() / "dimensions.csv";
    {
        std::ofstream stream(dimensions);
        stream << "pool_id,slot_id\nP01,T01\nP01,T02\n";
    }
    fish::ReviewOptions options;
    options.input_path = ledger.path().parent_path().string();
    options.ledger_path = ledger.path().string();
    options.dimensions_path = dimensions.string();
    options.threads = 1;
    options.skip_outputs = true;
    const fish::ReviewResult result = fish::run_review(options);
    ASSERT_EQ(result.cells.size(), 2U);
    EXPECT_EQ(result.cells[1].verdict, "INADMISSIBLE");
    EXPECT_EQ(result.cells[1].inadmissible_reason, "whole_slot_missing");
    EXPECT_EQ(result.validation.missing_slots, 1U);
}

TEST(FishReview, HeaderCommentsAndLowActivityShare) {
    TempLedger ledger(
        "# generated fixture\n"
        "fish_id pool_id slot_id segment_no duration_ms displacement speed "
        "activity valid_mask tail_padding completeness\n"
        "F1 P01 T01 1 100 20 1 1 1 0 1\n"
        "F1 P01 T01 2 100 0 0 0 1 0 1\n"
        "F1 P01 T01 3 100 0 0 0 1 0 1\n"
        "F1 P01 T01 4 100 0 0 0 1 0 1\n"
        "F2 P01 T01 1 100 20 1 1 1 0 1\n"
        "F2 P01 T01 2 100 20 1 1 1 0 1\n"
        "F2 P01 T01 3 100 0 0 0 1 0 1\n"
        "F2 P01 T01 4 100 0 0 0 1 0 1\n");
    const fish::ReviewResult result = review(ledger);
    ASSERT_EQ(result.cells.size(), 1U);
    EXPECT_EQ(result.cells[0].canonical.total_fish, 2U);
    EXPECT_EQ(result.cells[0].canonical.active_fish, 1U);
    EXPECT_EQ(result.cells[0].zero_active_fish, 0U);
    EXPECT_EQ(result.cells[0].bad_segments.size(), 0U);
}
