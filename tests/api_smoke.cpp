#include "waste_assign.h"

#include <cassert>
#include <string>

namespace {

waste::Geometry fixture() {
    waste::Geometry geometry;
    geometry.min_x = 0;
    geometry.min_y = 0;
    geometry.max_x = 200;
    geometry.max_y = 100;
    geometry.regions.push_back(waste::Region{"R00", "left"});
    geometry.regions.push_back(waste::Region{"R01", "right"});

    waste::ServiceArea left;
    left.area_id = "A00000";
    left.region_id = "R00";
    left.outer.vertices = {{0, 0}, {100, 0}, {100, 100}, {0, 100}};
    left.holes.push_back(waste::Ring{{{10, 10}, {90, 10}, {90, 90}, {10, 90}}});
    left.hole_ids.push_back("H00000");

    waste::ServiceArea right;
    right.area_id = "A00001";
    right.region_id = "R01";
    right.outer.vertices = {{100, 0}, {200, 0}, {200, 100}, {100, 100}};

    geometry.areas.push_back(left);
    geometry.areas.push_back(right);
    return geometry;
}

}  // namespace

int main() {
    waste::Kernel fast(fixture(), waste::KernelMode::Indexed, 16);
    waste::Kernel naive(fixture(), waste::KernelMode::Recompute, 16);
    struct Case {
        waste::Point point;
        bool assigned;
        std::string area;
        std::string category;
    };
    const Case cases[] = {
        {{50, 50}, false, "", "inside_hole"},
        {{100, 50}, true, "A00000", "boundary_shared_edge"},
        {{100, 0}, true, "A00000", "boundary_shared_vertex"},
        {{105, 50}, true, "A00000", "boundary_hole_edge"},
        {{150, 50}, true, "A00001", "interior"},
        {{-1, 50}, false, "", "outside_all"},
    };
    for (const Case& item : cases) {
        waste::Assignment a = fast.assign(item.point);
        waste::Assignment b = naive.assign(item.point);
        assert(a.assigned == item.assigned);
        assert(a.area_id == item.area);
        assert(waste::evidence_category_name(a.category) == item.category);
        assert(a.assigned == b.assigned);
        assert(a.area_id == b.area_id);
        assert(waste::evidence_category_name(a.category) == waste::evidence_category_name(b.category));
        assert(a.boundary_candidates == b.boundary_candidates);
    }
    return 0;
}
