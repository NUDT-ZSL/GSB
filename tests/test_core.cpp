#include "sectorledger/core.hpp"
#include "sectorledger/output.hpp"

#include <cmath>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#ifndef SECTORLEDGER_SOURCE_DIR
#define SECTORLEDGER_SOURCE_DIR "."
#endif

using namespace sectorledger;

namespace {

int failures = 0;
int checks = 0;

void check(bool condition, const std::string& message) {
  ++checks;
  if (!condition) {
    ++failures;
    std::cerr << "FAIL: " << message << '\n';
  }
}

bool nearEqual(double actual, double expected, double tolerance = 1e-12) {
  return std::fabs(actual - expected) <= tolerance;
}

std::string corpusPath(const std::string& relative) {
  return std::string(SECTORLEDGER_SOURCE_DIR) + "/" + relative;
}

Point makePoint(const std::string& id, double angle, double radius = 10.0) {
  Point point;
  point.id = id;
  point.angle_deg = angle;
  point.radius_mm = radius;
  return point;
}

}  // namespace

int main() {
  check(nearEqual(wrapDegrees360(377.5), 17.5), "wrap positive beyond circle");
  check(nearEqual(wrapDegrees360(-10.0), 350.0), "wrap negative angle");
  check(nearEqual(wrapDegrees360(360.0), 0.0), "wrap full circle to zero");
  check(nearEqual(circularDistanceDegrees(359.86, 0.0), 0.14, 1e-12),
        "circular distance across zero");

  Definition mainDefinition =
      Definition::load(corpusPath("artifacts/acceptance/corpus/base/definition.json"));
  check(mainDefinition.sectorCount() == 24, "main definition has 24 sectors");
  check(mainDefinition.cuts_deg.size() == 24, "main normalized cuts has 24 entries");
  check(nearEqual(mainDefinition.cuts_deg.front(), 0.0), "first normalized cut is zero");
  check(nearEqual(mainDefinition.cuts_deg.back(), 345.0), "last normalized cut is 345");
  check(mainDefinition.fingerprint.size() == 16, "fingerprint is 16 hex chars");

  Decision first = mainDefinition.decide(174.03685430410846);
  check(first.sector == 11, "P1 canonical sector is 11");
  check(first.verdict == Verdict::Interior, "P1 is interior");
  check(first.boundary_index == 10, "P1 nearest boundary index is 10");
  check(nearEqual(first.boundary_angle_deg, 167.5), "P1 boundary angle is 167.5");
  check(nearEqual(first.distance_to_boundary_deg, 6.5368543041084592, 1e-12),
        "P1 boundary distance");

  Decision startExact = mainDefinition.decide(17.5);
  check(startExact.sector == 1, "start boundary owner is sector 1");
  check(startExact.verdict == Verdict::Boundary, "start exact is boundary");
  check(startExact.distance_to_boundary_deg == 0.0, "start boundary distance zero");

  Decision closureExact = mainDefinition.decide(377.5);
  check(closureExact.sector == 1, "cyclic final boundary owner is sector 1");
  check(closureExact.verdict == Verdict::Boundary, "cyclic final exact is boundary");
  check(closureExact.boundary_angle_deg == 17.5, "cyclic boundary reports start representative");

  Decision leftOverlap = mainDefinition.decide(17.36);
  check(leftOverlap.sector == 24, "left closure overlap belongs to sector 24");
  check(leftOverlap.verdict == Verdict::Overlap, "17.36 is overlap");
  check(nearEqual(leftOverlap.distance_to_boundary_deg, 0.13999999999998636, 1e-12),
        "left overlap floating distance");

  Decision rightClosureOverlap = mainDefinition.decide(377.535);
  check(rightClosureOverlap.sector == 1, "right closure overlap belongs to sector 1");
  check(rightClosureOverlap.verdict == Verdict::Overlap, "377.535 is overlap");

  Decision secondBoundary = mainDefinition.decide(32.5);
  check(secondBoundary.sector == 2 && secondBoundary.verdict == Verdict::Boundary,
        "B1 exact belongs sector 2");

  Decision belowB1 = mainDefinition.decide(32.49);
  check(belowB1.sector == 1 && belowB1.verdict == Verdict::Overlap,
        "point below B1 keeps canonical sector 1 and overlap mark");
  Decision aboveB1 = mainDefinition.decide(32.51);
  check(aboveB1.sector == 2 && aboveB1.verdict == Verdict::Overlap,
        "point above B1 keeps canonical sector 2 and overlap mark");

  Definition zeroOverlap =
      Definition::load(corpusPath("artifacts/acceptance/edge/overlap_zero/definition.json"));
  Decision zeroExact = zeroOverlap.decide(12.0);
  check(zeroExact.sector == 1 && zeroExact.verdict == Verdict::Boundary,
        "zero overlap exact boundary remains boundary");
  Decision zeroNear = zeroOverlap.decide(12.000000999999999);
  check(zeroNear.sector == 1 && zeroNear.verdict == Verdict::Interior,
        "zero overlap near boundary is interior");

  Definition eightDefinition =
      Definition::load(corpusPath("artifacts/acceptance/edge/single/definition.json"));
  Decision single = eightDefinition.decide(37.25);
  check(single.sector == 1 && single.verdict == Verdict::Interior, "single fixture belongs sector 1");
  check(nearEqual(single.boundary_angle_deg, 45.0), "single nearest boundary 45");
  check(nearEqual(single.distance_to_boundary_deg, 7.75), "single distance 7.75");

  Decision sameBoundary = eightDefinition.decide(90.0);
  check(sameBoundary.sector == 3 && sameBoundary.verdict == Verdict::Boundary,
        "90 degree boundary belongs sector 3");

  Definition largeDefinition =
      Definition::load(corpusPath("artifacts/acceptance/edge/sectors_4096/definition.json"));
  check(largeDefinition.sectorCount() >= 4096, "4096 sector definition loads");
  Decision largeZero = largeDefinition.decide(0.0);
  check(largeZero.sector == 1 && largeZero.verdict == Verdict::Boundary,
        "4096 first boundary");
  Decision largeSecond = largeDefinition.decide(0.087890625);
  check(largeSecond.sector == 2 && largeSecond.verdict == Verdict::Boundary,
        "4096 second boundary");
  Decision largeInterior = largeDefinition.decide(0.011425781250000001);
  check(largeInterior.sector == 1 && largeInterior.verdict == Verdict::Interior,
        "4096 dense interior");

  std::vector<Point> emptyPoints;
  ReviewEngine oneThread(mainDefinition, 1);
  BatchStats emptyStats = oneThread.review(emptyPoints);
  check(emptyStats.points == 0 && emptyStats.sectors.size() == 24, "empty batch complete");

  std::vector<Point> onePoint = {makePoint("SINGLE", 37.25)};
  ReviewEngine edgeEngine(eightDefinition, 1);
  BatchStats oneStats = edgeEngine.review(onePoint);
  check(oneStats.points == 1 && oneStats.sectors[0].count == 1, "single point accounting");

  std::vector<Point> sameDirection;
  for (int index = 0; index < 2000; ++index) {
    sameDirection.push_back(makePoint("DIR-" + std::to_string(index), 0.0, 10.0 + index));
  }
  BatchStats directionStats = edgeEngine.review(sameDirection);
  check(directionStats.sectors[0].count == 2000, "all same direction count sector one");
  check(directionStats.boundary_hits == 2000, "angle zero with zero overlap is boundary");

  std::vector<Point> parallelPoints;
  for (int index = 0; index < 120000; ++index) {
    double angle = static_cast<double>((index * 97) % 360000) / 1000.0;
    parallelPoints.push_back(makePoint("P-" + std::to_string(index), angle));
  }
  std::vector<Decision> sequentialDecisions;
  BatchStats sequential = oneThread.review(parallelPoints, &sequentialDecisions);
  ReviewEngine eightThreads(mainDefinition, 8);
  std::vector<Decision> parallelDecisions;
  BatchStats parallel = eightThreads.review(parallelPoints, &parallelDecisions);
  check(sequential.points == parallel.points, "parallel point count");
  check(sequential.boundary_hits == parallel.boundary_hits, "parallel boundary counts");
  check(sequential.overlap_hits == parallel.overlap_hits, "parallel overlap counts");
  bool decisionsMatch = sequentialDecisions.size() == parallelDecisions.size();
  for (size_t index = 0; decisionsMatch && index < sequentialDecisions.size(); ++index) {
    if (sequentialDecisions[index].sector != parallelDecisions[index].sector ||
        sequentialDecisions[index].verdict != parallelDecisions[index].verdict) {
      decisionsMatch = false;
    }
  }
  check(decisionsMatch, "parallel decisions match sequential decisions");

  std::vector<Point> reversed = parallelPoints;
  std::reverse(reversed.begin(), reversed.end());
  BatchStats reversedStats = eightThreads.review(reversed);
  bool countsMatch = reversedStats.sectors.size() == sequential.sectors.size();
  for (size_t sector = 0; countsMatch && sector < sequential.sectors.size(); ++sector) {
    countsMatch = reversedStats.sectors[sector].count == sequential.sectors[sector].count;
  }
  check(countsMatch, "submission reversal preserves sector counts");

  Point parsed;
  std::string parseError;
  check(readJsonlPointLine(
            "{\"point_id\":\"P0001\",\"angle_deg\":123.25,\"radius_mm\":45.5}",
            parsed, &parseError),
        "JSONL point parser accepts fixed schema");
  check(parsed.id == "P0001" && nearEqual(parsed.angle_deg, 123.25) &&
            nearEqual(parsed.radius_mm, 45.5),
        "JSONL point fields parsed");

  RunLabels labels{"test-batch", "test-split", "test-order"};
  std::string detail = detailJsonLine(onePoint[0], single, eightDefinition, labels);
  check(detail.find("\"sector\":1") != std::string::npos, "detail contains sector");
  check(detail.find("\"verdict\":\"interior\"") != std::string::npos, "detail contains verdict");
  check(detail.find("test-split") != std::string::npos, "detail carries split label");
  std::string summary = summaryJson(eightDefinition, oneStats, labels);
  check(summary.find("\"sector_count_sum\":1") != std::string::npos, "summary self-consistent sum");

  check(nearEqual(percentileLinear({1.0, 2.0, 3.0, 4.0}, 95.0), 3.85, 1e-12),
        "linear percentile");

  std::cout << "sectorledger_unit checks=" << checks << " failures=" << failures << '\n';
  return failures == 0 ? 0 : 1;
}
