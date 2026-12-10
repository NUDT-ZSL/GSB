#include "celllab/celllab.hpp"

#include <cassert>
#include <cmath>
#include <string>
#include <vector>

int main() {
  using namespace celllab;

  const std::vector<std::string> parsed = parseCsvLine("R1,S01,P1,A01,\"a,b\";x,12");
  assert(parsed.size() == 7);
  assert(parsed[0] == "R1");
  assert(parsed[4] == "a,b;x");
  assert(parsed[6] == "12");

  assert(std::abs(weightedPlateRatio(600.0, 20.0) - 30.0) < 1e-12);
  assert(weightedPlateRatio(100.0, 0.0) == 0.0);

  assert(medianSorted({3.0, 1.0, 2.0}) == 2.0);
  assert(std::abs(medianSorted({1.0, 2.0, 3.0, 4.0}) - 2.5) < 1e-12);
  assert(medianSorted({}) == 0.0);

  ObservationInput observation;
  observation.record_id = "R-TEST";
  observation.scheme_id = "S01";
  observation.plate_id = "P01";
  observation.well_id = "A01";
  observation.dilution_factor = 2.0;
  observation.scale_factor = 3.0;
  observation.count = 100;
  observation.area = 10.0;
  observation.fields = 2.0;
  const std::string ledger = attributionJsonLine(observation);
  assert(ledger.find("R-TEST") != std::string::npos);
  assert(ledger.find("\"adjusted_count\":600") != std::string::npos);
  assert(ledger.find("\"capacity_weight\":20") != std::string::npos);
  assert(ledger.find("F01") != std::string::npos);

  assert(jsonEscape("a\"b\\c\n") == "a\\\"b\\\\c\\n");
  assert(formatNumber(1.0) == "1");

  return 0;
}
