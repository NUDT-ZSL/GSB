#include "archaeodensity/core.hpp"
#include "archaeodensity/json.hpp"

#include <cassert>
#include <cmath>
#include <iostream>
#include <vector>

namespace {

void test_json() {
    const ad::Json value = ad::Json::parse(
        "{\"a\":1,\"b\":[2,3.5,\"x\"],\"c\":{\"d\":null,\"e\":true}}");
    assert(value.is_object());
    assert(value.at("a").number() == 1.0);
    assert(value.at("b").array().size() == 3);
    assert(value.at("b").array()[2].string() == "x");
    assert(value.at("c").at("d").is_null());
    assert(value.at("c").at("e").boolean());
}

void test_mapping() {
    ad::LayerSplit split;
    split.id = "test";
    split.group_names = {"low", "high"};
    split.by_name["L1"] = 0;
    split.by_name["L2"] = 1;
    assert(split.group_for(1, "L1") == 0);
    assert(split.group_for(2, "L2") == 1);

    ad::AreaScheme scheme;
    scheme.id = "area";
    scheme.edges = {0.0, 5.0, 10.0, 1.0e12};
    scheme.names = {"small", "medium", "large"};
    assert(scheme.bin(2.0) == 0);
    assert(scheme.bin(7.0) == 1);
    assert(scheme.bin(100.0) == 2);
}

void test_rng_and_percentile() {
    ad::Rng a(42);
    ad::Rng b(42);
    for (int i = 0; i < 100; ++i) assert(a.next() == b.next());
    std::vector<double> values = {4.0, 1.0, 3.0, 2.0};
    assert(ad::percentile(values, 0.5) >= 2.0);
    assert(ad::percentile(values, 0.5) <= 3.0);
}

void test_estimator() {
    ad::Dataset ds;
    ds.cfg.categories = {"pottery"};
    ds.cfg.bootstrap_reps = 30;
    ds.cfg.confidence = 0.95;
    ds.cfg.seed = 7;
    ds.cfg.grid_size_m = 2.0;
    ds.cfg.k_neighbors = 3;
    ds.zones = {"all"};
    ds.zone_index["all"] = 0;

    ad::LayerSplit split;
    split.id = "all";
    split.group_names = {"all"};
    split.by_number[1] = 0;
    ds.cfg.layer_splits.push_back(split);
    ad::AreaScheme scheme;
    scheme.id = "all";
    scheme.edges = {0.0, 1000.0};
    scheme.names = {"all"};
    ds.cfg.area_schemes.push_back(scheme);

    for (int i = 0; i < 4; ++i) {
        ad::FrameUnit unit;
        unit.id = "T" + std::to_string(i);
        unit.area = 1.0;
        unit.layer = 1;
        unit.layer_name = "L1";
        unit.x = static_cast<double>(i);
        unit.zone = "all";
        ds.frame.push_back(unit);

        ad::Record record;
        record.id = unit.id;
        record.area = 1.0;
        record.layer = 1;
        record.layer_name = "L1";
        record.x = static_cast<double>(i);
        record.zone = "all";
        record.completeness = 0;
        record.observed_count = {2.0 + i};
        record.observed = {1};
        ds.records.push_back(record);
        ds.frame_area += 1.0;
    }
    std::vector<int> idx = {0, 1, 2, 3};
    ad::ImputeResult impute = ad::compute_imputation(ds, idx, true);
    ad::ComboResult combo = ad::estimate_combo(ds, idx, impute, split, scheme, 30, 0.95, 7);
    assert(std::abs(combo.density[0] - 3.5) < 1e-12);
    assert(combo.count_estimate[0] > 13.0);
    assert(combo.count_estimate[0] < 15.0);

    ds.records[3].completeness = 2;
    ds.records[3].observed = {0};
    ds.records[3].observed_count = {ad::kNaN};
    impute = ad::compute_imputation(ds, idx, true);
    combo = ad::estimate_combo(ds, idx, impute, split, scheme, 30, 0.95, 7);
    assert(std::isfinite(combo.density[0]));
    assert(combo.density[0] > 2.0);
    assert(combo.density[0] < 5.0);
}

}  // namespace

int main() {
    test_json();
    test_mapping();
    test_rng_and_percentile();
    test_estimator();
    std::cout << "archaeodensity core tests passed\n";
    return 0;
}
