#include "sectorledger/core.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <string>

#ifndef SECTORLEDGER_SOURCE_DIR
#define SECTORLEDGER_SOURCE_DIR "."
#endif

using namespace sectorledger;

TEST(DefinitionContract, MainCorpusZeroAmbiguityRules) {
  Definition definition =
      Definition::load(std::string(SECTORLEDGER_SOURCE_DIR) +
                        "/artifacts/acceptance/corpus/base/definition.json");
  EXPECT_EQ(definition.sectorCount(), 24);

  EXPECT_EQ(definition.decide(17.5).sector, 1);
  EXPECT_EQ(definition.decide(17.5).verdict, Verdict::Boundary);
  EXPECT_EQ(definition.decide(377.5).sector, 1);
  EXPECT_EQ(definition.decide(377.5).verdict, Verdict::Boundary);

  Decision left = definition.decide(17.36);
  EXPECT_EQ(left.sector, 24);
  EXPECT_EQ(left.verdict, Verdict::Overlap);

  Decision right = definition.decide(377.535);
  EXPECT_EQ(right.sector, 1);
  EXPECT_EQ(right.verdict, Verdict::Overlap);

  Decision interior = definition.decide(174.03685430410846);
  EXPECT_EQ(interior.sector, 11);
  EXPECT_EQ(interior.verdict, Verdict::Interior);
  EXPECT_NEAR(interior.distance_to_boundary_deg, 6.5368543041084592, 1e-12);
}

TEST(DefinitionContract, FourThousandNinetySixSectors) {
  Definition definition = Definition::load(std::string(SECTORLEDGER_SOURCE_DIR) +
                                           "/artifacts/acceptance/edge/sectors_4096/definition.json");
  ASSERT_GE(definition.sectorCount(), 4096);
  EXPECT_EQ(definition.decide(0.0).verdict, Verdict::Boundary);
  EXPECT_EQ(definition.decide(0.087890625).sector, 2);
  EXPECT_EQ(definition.decide(0.087890625).verdict, Verdict::Boundary);
}

TEST(EngineContract, EmptyAndSingleBatchesAreComplete) {
  Definition definition = Definition::load(std::string(SECTORLEDGER_SOURCE_DIR) +
                                           "/artifacts/acceptance/edge/single/definition.json");
  ReviewEngine engine(definition, 2);
  std::vector<Point> empty;
  BatchStats emptyStats = engine.review(empty);
  EXPECT_EQ(emptyStats.points, 0U);
  EXPECT_EQ(emptyStats.sectors.size(), 8U);

  Point point{"EDGE-SINGLE-0001", 37.25, 12.0, 0};
  BatchStats one = engine.review(std::vector<Point>{point});
  EXPECT_EQ(one.points, 1U);
  EXPECT_EQ(one.sectors[0].count, 1U);
  EXPECT_EQ(one.sectors[1].count, 0U);
}

TEST(ThreadingContract, ParallelAndSequentialAgree) {
  Definition definition = Definition::load(std::string(SECTORLEDGER_SOURCE_DIR) +
                                           "/artifacts/acceptance/corpus/base/definition.json");
  std::vector<Point> points;
  points.reserve(50000);
  for (int index = 0; index < 50000; ++index) {
    points.push_back(Point{"P" + std::to_string(index),
                           static_cast<double>((index * 137) % 36000) / 100.0, 20.0});
  }
  ReviewEngine sequentialEngine(definition, 1);
  ReviewEngine parallelEngine(definition, 4);
  std::vector<Decision> sequential;
  std::vector<Decision> parallel;
  BatchStats sequentialStats = sequentialEngine.review(points, &sequential);
  BatchStats parallelStats = parallelEngine.review(points, &parallel);
  ASSERT_EQ(sequential.size(), parallel.size());
  EXPECT_EQ(sequentialStats.boundary_hits, parallelStats.boundary_hits);
  EXPECT_EQ(sequentialStats.overlap_hits, parallelStats.overlap_hits);
  for (size_t index = 0; index < sequential.size(); ++index) {
    EXPECT_EQ(sequential[index].sector, parallel[index].sector) << index;
    EXPECT_EQ(static_cast<int>(sequential[index].verdict),
              static_cast<int>(parallel[index].verdict)) << index;
  }
}
