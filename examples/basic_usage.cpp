#include "landscape/candidate_kernel.hpp"

#include <iostream>

int main() {
  using namespace landscape;

  std::vector<Point> points = {
      {"P-001", "tree", 0.0, 0.0, 80.0, 120.0},
      {"P-002", "tree", 1.0, 0.0, 70.0, 110.0},
      {"P-003", "shrub", 5.0, 2.0, 20.0, 30.0},
  };
  CandidateKernel kernel(std::move(points));

  Query query;
  query.x_m = 0.0;
  query.y_m = 0.0;
  query.radius_m = 6.0;
  query.limit = 2;
  query.category_id = kernel.category_id("tree");

  const QueryResult result = kernel.query(query);
  std::cout << "top tree candidates:\n";
  for (const Hit& hit : result.hits) {
    std::cout << kernel.point_id(hit.point_index)
              << " distance_squared=" << hit.distance_squared_m2 << '\n';
  }
  return 0;
}
