#include "embroidery/model.hpp"
#include "embroidery/report.hpp"
#include "embroidery/util.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <random>
#include <string>
#include <unistd.h>
#include <vector>

namespace embroidery {
namespace {

namespace fs = std::filesystem;

void PutLittleEndian16(uint8_t* pointer, uint16_t value) {
    pointer[0] = static_cast<uint8_t>(value & 0xff);
    pointer[1] = static_cast<uint8_t>((value >> 8) & 0xff);
}

void PutLittleEndian32(uint8_t* pointer, uint32_t value) {
    for (int index = 0; index < 4; ++index) {
        pointer[index] = static_cast<uint8_t>((value >> (8 * index)) & 0xff);
    }
}

void PutLittleEndian64(uint8_t* pointer, uint64_t value) {
    for (int index = 0; index < 8; ++index) {
        pointer[index] = static_cast<uint8_t>((value >> (8 * index)) & 0xff);
    }
}

void WriteRecord(std::ofstream& output, const StitchRecord& record) {
    std::array<uint8_t, kWireRecordSize> wire{};
    PutLittleEndian32(wire.data() + 0, static_cast<uint32_t>(record.station_id));
    PutLittleEndian32(wire.data() + 4, record.color_id);
    PutLittleEndian32(wire.data() + 8, record.stitch_index);
    PutLittleEndian32(wire.data() + 12, static_cast<uint32_t>(record.x));
    PutLittleEndian32(wire.data() + 16, static_cast<uint32_t>(record.y));
    PutLittleEndian16(wire.data() + 20, record.scale_code);
    PutLittleEndian16(wire.data() + 22, record.flags);
    PutLittleEndian64(wire.data() + 24, record.timestamp);
    output.write(reinterpret_cast<const char*>(wire.data()),
                 static_cast<std::streamsize>(wire.size()));
}

std::string MakeTempDirectory(const std::string& name) {
    static std::atomic<uint64_t> counter{0};
    fs::path directory = fs::temp_directory_path() /
                          ("embroidery-test-" + name + "-" + std::to_string(getpid()) + "-" +
                           std::to_string(counter.fetch_add(1)));
    fs::create_directories(directory);
    return directory.string();
}

void WriteText(const std::string& path, const std::string& contents) {
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    output << contents;
}

struct TestCorpus {
    std::string directory;
    std::string records;
    std::string stations;
    std::string colors;
    std::string boundary;
    std::string scales;
};

TestCorpus CreateCorpus(const std::string& name, const std::vector<StitchRecord>& records,
                        const std::vector<int32_t>& station_ids = {1},
                        const std::vector<uint32_t>& color_ids = {1, 2},
                        const std::string& boundary_contents =
                            "x_min=-100000000\nx_max=100000000\n"
                            "y_min=-100000000\ny_max=100000000\n",
                        const std::string& scales_contents = "default_mm_per_tick=0.001\n") {
    TestCorpus corpus;
    corpus.directory = MakeTempDirectory(name);
    corpus.records = corpus.directory + "/records.bin";
    corpus.stations = corpus.directory + "/stations.txt";
    corpus.colors = corpus.directory + "/colors.txt";
    corpus.boundary = corpus.directory + "/boundary.properties";
    corpus.scales = corpus.directory + "/scales.properties";

    std::ofstream record_output(corpus.records, std::ios::binary | std::ios::trunc);
    for (const StitchRecord& record : records) WriteRecord(record_output, record);

    std::string station_text;
    for (int32_t id : station_ids) station_text += std::to_string(id) + "\n";
    std::string color_text;
    for (uint32_t id : color_ids) color_text += std::to_string(id) + "\n";
    WriteText(corpus.stations, station_text);
    WriteText(corpus.colors, color_text);
    WriteText(corpus.boundary, boundary_contents);
    WriteText(corpus.scales, scales_contents);
    return corpus;
}

AnalyzeOptions OptionsFor(const TestCorpus& corpus,
                         const std::vector<std::string>& record_paths = {}) {
    AnalyzeOptions options;
    options.batch_id = "unit-batch";
    options.record_paths = record_paths.empty() ? std::vector<std::string>{corpus.records}
                                                : record_paths;
    options.stations_path = corpus.stations;
    options.colors_path = corpus.colors;
    options.boundary_path = corpus.boundary;
    options.scales_path = corpus.scales;
    return options;
}

const CellStats& FindCell(const AnalysisResult& result, int32_t station, uint32_t color) {
    auto found = std::find_if(result.cells.begin(), result.cells.end(),
                              [&](const CellStats& cell) {
                                  return cell.station_id == station && cell.color_id == color;
                              });
    EXPECT_NE(found, result.cells.end());
    return *found;
}

StitchRecord MakeRecord(int32_t station, uint32_t color, uint32_t index, int32_t x, int32_t y,
                        uint16_t scale_code = 0, uint64_t timestamp = 1) {
    StitchRecord record;
    record.station_id = station;
    record.color_id = color;
    record.stitch_index = index;
    record.x = x;
    record.y = y;
    record.scale_code = scale_code;
    record.timestamp = timestamp;
    return record;
}

std::vector<StitchRecord> DuplicateAndShuffle(const std::vector<StitchRecord>& canonical,
                                               uint32_t seed) {
    std::vector<StitchRecord> rows;
    rows.reserve(canonical.size() * 2);
    for (const StitchRecord& record : canonical) {
        rows.push_back(record);
        rows.push_back(record);
    }
    std::mt19937 random(seed);
    std::shuffle(rows.begin(), rows.end(), random);
    return rows;
}

TEST(EmbroideryCoreTest, DecodesLittleEndianAndAcceptsInt32Boundary) {
    const std::string boundary =
        "x_min=-2147483648\nx_max=2147483647\n"
        "y_min=-2147483648\ny_max=2147483647\n";
    TestCorpus corpus = CreateCorpus(
        "boundary", {MakeRecord(7, 9, 42, INT32_MIN, INT32_MAX)}, {7}, {9}, boundary);
    AnalysisResult result = Analyze(OptionsFor(corpus));
    ASSERT_EQ(result.cells.size(), 1u);
    const CellStats& cell = result.cells.front();
    EXPECT_EQ(cell.stitch_count, 1u);
    EXPECT_EQ(cell.out_of_bounds_count, 0u);
    EXPECT_EQ(cell.color_segment_count, 1u);
    EXPECT_FALSE(cell.has_average_distance);
    EXPECT_EQ(result.verdict.decision_code, "SENDABLE");
    EXPECT_TRUE(RenderReportJson(result).find("\"send_to_machine\": true") != std::string::npos);
}

TEST(EmbroideryCoreTest, DeduplicatesReportsAndCountsRunsAndRunInternalDistances) {
    std::vector<StitchRecord> canonical = {
        MakeRecord(1, 1, 1, 0, 0),
        MakeRecord(1, 1, 2, 1000, 0),
        MakeRecord(1, 2, 3, 2000, 0),
        MakeRecord(1, 2, 4, 2000, 3000),
        MakeRecord(1, 1, 5, 4000, 0),
    };
    TestCorpus corpus = CreateCorpus("dedup", DuplicateAndShuffle(canonical, 20261211));
    AnalysisResult result = Analyze(OptionsFor(corpus));

    EXPECT_EQ(result.totals.input_records, 10u);
    EXPECT_EQ(result.totals.unique_stitches, 5u);
    EXPECT_EQ(result.totals.duplicate_records, 5u);

    const CellStats& color_one = FindCell(result, 1, 1);
    EXPECT_EQ(color_one.stitch_count, 3u);
    EXPECT_EQ(color_one.color_segment_count, 2u);
    EXPECT_EQ(color_one.distance_gap_count, 1u);
    EXPECT_NEAR(color_one.average_stitch_distance_mm, 1.0L, 1e-18L);

    const CellStats& color_two = FindCell(result, 1, 2);
    EXPECT_EQ(color_two.stitch_count, 2u);
    EXPECT_EQ(color_two.color_segment_count, 1u);
    EXPECT_EQ(color_two.distance_gap_count, 1u);
    EXPECT_NEAR(color_two.average_stitch_distance_mm, 3.0L, 1e-18L);

    EXPECT_EQ(result.totals.out_of_bounds_stitches, 0u);
    EXPECT_EQ(result.verdict.decision_code, "SENDABLE");
}

TEST(EmbroideryCoreTest, RetainsZeroStationAndEveryLegalCell) {
    TestCorpus corpus = CreateCorpus("zero-station", {MakeRecord(1, 1, 1, 10, 20)},
                                     {1, 2}, {1, 2});
    AnalysisResult result = Analyze(OptionsFor(corpus));
    EXPECT_EQ(result.cells.size(), 4u);
    EXPECT_EQ(result.totals.empty_unit_count, 3u);
    EXPECT_EQ(FindCell(result, 2, 1).stitch_count, 0u);
    EXPECT_EQ(FindCell(result, 2, 2).average_status, "empty_unit");
    EXPECT_EQ(FindCell(result, 1, 2).stitch_count, 0u);

    std::string csv_path = corpus.directory + "/cells.csv";
    WriteCellsCsv(result, csv_path);
    std::string csv = ReadFileToString(csv_path);
    EXPECT_NE(csv.find("2,1,0,0,0,0,"), std::string::npos);
    EXPECT_EQ(result.verdict.decision_code, "SENDABLE");
}

TEST(EmbroideryCoreTest, ReturnsExactStationColorScopeForOutOfBounds) {
    const std::string boundary =
        "x_min=-100\nx_max=100\ny_min=-100\ny_max=100\n";
    TestCorpus corpus = CreateCorpus("oob", {MakeRecord(3, 7, 1, 101, 0)},
                                     {3}, {7}, boundary);
    AnalysisResult result = Analyze(OptionsFor(corpus));
    const CellStats& cell = FindCell(result, 3, 7);
    EXPECT_EQ(cell.out_of_bounds_count, 1u);
    EXPECT_TRUE(cell.blocked);
    EXPECT_EQ(result.verdict.decision_code, "RETURN_REQUIRED");
    ASSERT_EQ(result.verdict.reason_codes.size(), 1u);
    EXPECT_EQ(result.verdict.reason_codes.front(), "OUT_OF_BOUNDS");
    ASSERT_EQ(result.verdict.return_units.size(), 1u);
    EXPECT_EQ(result.verdict.return_units.front().station_id, 3);
    EXPECT_EQ(result.verdict.return_units.front().color_id, 7);
    EXPECT_EQ(result.verdict.return_units.front().out_of_bounds_count, 1u);
    EXPECT_TRUE(RenderReportJson(result).find("\"return_scope\"") != std::string::npos);
}

TEST(EmbroideryCoreTest, PartitionAndOrderDoNotChangeUnitStatistics) {
    std::vector<StitchRecord> canonical = {
        MakeRecord(1, 1, 1, 0, 0),
        MakeRecord(1, 1, 2, 1000, 0),
        MakeRecord(1, 2, 3, 1000, 1000),
        MakeRecord(1, 2, 4, 2000, 1000),
        MakeRecord(2, 1, 1, -500, 500),
    };
    std::vector<StitchRecord> rows = DuplicateAndShuffle(canonical, 987654);
    TestCorpus corpus = CreateCorpus("partition", rows, {1, 2}, {1, 2});

    AnalysisResult whole = Analyze(OptionsFor(corpus));

    std::string first_path = corpus.directory + "/part-0.bin";
    std::string second_path = corpus.directory + "/part-1.bin";
    std::ofstream first(first_path, std::ios::binary | std::ios::trunc);
    std::ofstream second(second_path, std::ios::binary | std::ios::trunc);
    size_t split = rows.size() / 2;
    for (size_t index = 0; index < rows.size(); ++index) {
        WriteRecord(index < split ? first : second, rows[index]);
    }
    first.close();
    second.close();

    AnalyzeOptions partition_options = OptionsFor(corpus, {first_path, second_path});
    AnalysisResult partitioned = Analyze(partition_options);
    ASSERT_EQ(whole.cells.size(), partitioned.cells.size());
    for (size_t index = 0; index < whole.cells.size(); ++index) {
        const CellStats& left = whole.cells[index];
        const CellStats& right = partitioned.cells[index];
        EXPECT_EQ(left.station_id, right.station_id);
        EXPECT_EQ(left.color_id, right.color_id);
        EXPECT_EQ(left.stitch_count, right.stitch_count);
        EXPECT_EQ(left.out_of_bounds_count, right.out_of_bounds_count);
        EXPECT_EQ(left.color_segment_count, right.color_segment_count);
        EXPECT_EQ(left.distance_gap_count, right.distance_gap_count);
        EXPECT_DOUBLE_EQ(static_cast<double>(left.distance_sum_mm),
                         static_cast<double>(right.distance_sum_mm));
    }
    EXPECT_EQ(whole.totals.duplicate_records, partitioned.totals.duplicate_records);
}

TEST(EmbroideryCoreTest, UsesWideIntegerIntermediateForExtremeCoordinates) {
    const std::string scales = "default_mm_per_tick=0.000001\n";
    std::vector<StitchRecord> records = {
        MakeRecord(1, 1, 1, INT32_MIN, INT32_MIN, 0),
        MakeRecord(1, 1, 2, INT32_MAX, INT32_MAX, 0),
    };
    TestCorpus corpus = CreateCorpus("extreme", records, {1}, {1},
                                     "x_min=-2147483648\nx_max=2147483647\n"
                                     "y_min=-2147483648\ny_max=2147483647\n",
                                     scales);
    AnalysisResult result = Analyze(OptionsFor(corpus));
    const CellStats& cell = FindCell(result, 1, 1);
    EXPECT_EQ(cell.out_of_bounds_count, 0u);
    ASSERT_TRUE(cell.has_average_distance);
    long double expected = sqrtl(2.0L) * 4294967295.0L * 0.000001L;
    EXPECT_NEAR(cell.average_stitch_distance_mm, expected, expected * 1e-18L);
    EXPECT_TRUE(std::isfinite(static_cast<double>(cell.average_stitch_distance_mm)));
}

}  // namespace
}  // namespace embroidery
