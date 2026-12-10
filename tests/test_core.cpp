#include <gtest/gtest.h>

#include <algorithm>
#include <string>
#include <vector>

#include "nightpatrol/evaluator.hpp"
#include "nightpatrol/expression.hpp"
#include "nightpatrol/json.hpp"
#include "nightpatrol/model.hpp"
#include "nightpatrol/query.hpp"
#include "nightpatrol/reconcile.hpp"

using namespace nightpatrol;

namespace {

TargetRecord make_target(std::string id, double brightness, double azimuth, double altitude,
                         double time_minute, std::uint32_t marker) {
  TargetRecord target;
  target.id = std::move(id);
  target.brightness = brightness;
  target.azimuth = azimuth;
  target.altitude = altitude;
  target.time_minute = time_minute;
  target.marker = marker;
  return target;
}

ViewSpec make_view(std::string id, std::string expression) {
  ViewSpec view;
  view.id = std::move(id);
  view.entry_index = 0;
  view.expression = std::move(expression);
  return view;
}

BatchInput make_small_batch() {
  BatchInput batch;
  batch.batch_id = "UNIT";
  batch.targets = {
      make_target("T-0", 120.0, 355.0, 40.0, 1320.0, 1u),
      make_target("T-1", 80.0, 20.0, 90.0, 300.0, 2u),
      make_target("T-2", 150.0, 180.0, 10.0, 720.0, 3u),
  };
  batch.views = {
      make_view("V-TRUE", "TRUE"),
      make_view("V-FALSE", "FALSE"),
      make_view("V-BRIGHT", "brightness >= 100"),
      make_view("V-AZ-WRAP", "azimuth BETWEEN 350 AND 10"),
      make_view("V-TIME-WRAP", "time BETWEEN \"20:00\" AND \"05:00\""),
      make_view("V-MARK", "(marker & 1) != 0"),
      make_view("V-NESTED",
                "((((brightness >= 100) AND (azimuth BETWEEN 350 AND 10)) OR "
                "(altitude > 80)) AND NOT FALSE)"),
      make_view("V-CHINESE", "亮度 >= 100 与 方位 >= 0"),
  };
  return batch;
}

}  // namespace

TEST(ExpressionTest, ParsesNestedBooleanAndCircularIntervals) {
  Expression expression = compile_expression(
      "((NOT (brightness < 90)) AND ((azimuth BETWEEN 350 AND 10) OR "
      "(time BETWEEN \"20:00\" AND \"05:00\") AND (marker & 1)))");
  ASSERT_TRUE(expression.valid) << expression.error;
  TargetRecord hit = make_target("H", 120, 355, 40, 1320, 1);
  TargetRecord azimuth_miss = make_target("A", 120, 20, 40, 720, 1);
  TargetRecord marker_miss = make_target("M", 120, 20, 40, 1320, 0);
  EXPECT_TRUE(evaluate_node(expression, expression.root, hit));
  EXPECT_FALSE(evaluate_node(expression, expression.root, azimuth_miss));
  EXPECT_FALSE(evaluate_node(expression, expression.root, marker_miss));
}

TEST(ExpressionTest, SupportsSymbolOperatorsAndChineseKeywords) {
  Expression symbols = compile_expression("!(brightness < 100) && azimuth <= 180");
  ASSERT_TRUE(symbols.valid) << symbols.error;
  EXPECT_TRUE(evaluate_node(symbols, symbols.root,
                            make_target("T", 120, 100, 0, 0, 0)));
  EXPECT_FALSE(evaluate_node(symbols, symbols.root,
                             make_target("T", 80, 100, 0, 0, 0)));
  Expression chinese = compile_expression("非(亮度 < 100) 或 高度 > 50");
  ASSERT_TRUE(chinese.valid) << chinese.error;
  EXPECT_TRUE(evaluate_node(chinese, chinese.root,
                            make_target("T", 80, 0, 60, 0, 0)));
}

TEST(ExpressionTest, RejectsMalformedExpression) {
  Expression expression = compile_expression("brightness >= AND");
  EXPECT_FALSE(expression.valid);
  EXPECT_FALSE(expression.error.empty());
}

TEST(BatchEvaluatorTest, ProducesMatrixAndStableAttribution) {
  BatchInput batch = make_small_batch();
  BatchEvaluator evaluator;
  BatchResult result;
  evaluator.evaluate(batch, result);

  EXPECT_EQ(result.target_count, 3u);
  EXPECT_EQ(result.view_count, batch.views.size());
  EXPECT_EQ(result.matrix.size(), batch.views.size() * 3u);
  EXPECT_EQ(result.hit_counts[0], 3u);
  EXPECT_EQ(result.hit_counts[1], 0u);
  EXPECT_EQ(result.hit_counts[2], 2u);
  EXPECT_EQ(result.hit_counts[3], 1u);
  EXPECT_EQ(result.hit_counts[4], 2u);
  EXPECT_EQ(result.hit_counts[5], 2u);
  EXPECT_EQ(result.hit_counts[6], 2u);
  EXPECT_EQ(result.hit_counts[7], 2u);

  EXPECT_EQ(evaluator.collect_hit_indices(result, 2), (std::vector<std::uint32_t>{0, 2}));
  EXPECT_EQ(evaluator.collect_hit_indices(result, 3), (std::vector<std::uint32_t>{0}));
  EXPECT_EQ(evaluator.collect_hit_indices(result, 6), (std::vector<std::uint32_t>{0, 1}));
  EXPECT_EQ(evaluator.collect_hit_indices(result, 7), (std::vector<std::uint32_t>{0, 2}));

  for (std::size_t v = 0; v < batch.views.size(); ++v) {
    auto hits = evaluator.collect_hit_indices(result, v);
    EXPECT_TRUE(std::is_sorted(hits.begin(), hits.end()));
    EXPECT_EQ(hits.size(), result.hit_counts[v]);
  }
}

TEST(BatchEvaluatorTest, SameTargetCanBelongToMultipleViews) {
  BatchInput batch;
  batch.batch_id = "MULTI";
  batch.targets = {make_target("SHARED", 120, 10, 50, 1320, 1),
                   make_target("OTHER", 10, 200, 0, 100, 0)};
  batch.views = {make_view("V1", "brightness >= 100"),
                 make_view("V2", "azimuth BETWEEN 0 AND 90"),
                 make_view("V3", "altitude BETWEEN 0 AND 100"),
                 make_view("V4", "time BETWEEN \"20:00\" AND \"05:00\""),
                 make_view("V5", "marker & 1")};
  BatchEvaluator evaluator;
  BatchResult result;
  evaluator.evaluate(batch, result);
  std::size_t shared_views = 0;
  for (std::size_t v = 0; v < batch.views.size(); ++v) {
    auto hits = evaluator.collect_hit_indices(result, v);
    if (std::find(hits.begin(), hits.end(), 0u) != hits.end()) ++shared_views;
  }
  EXPECT_EQ(shared_views, 5u);
}

TEST(BatchEvaluatorTest, HandlesEmptyBatchWithoutWaiting) {
  BatchInput batch;
  batch.batch_id = "EMPTY";
  batch.views = {make_view("TRUE-V", "TRUE"), make_view("FALSE-V", "FALSE")};
  BatchEvaluator evaluator;
  BatchResult result;
  evaluator.evaluate(batch, result);
  EXPECT_EQ(result.target_count, 0u);
  EXPECT_EQ(result.view_count, 2u);
  EXPECT_TRUE(result.matrix.empty());
  EXPECT_EQ(result.hit_counts[0], 0u);
  EXPECT_EQ(result.hit_counts[1], 0u);
}

TEST(QueryTest, ViewAndTargetQueriesMatchMatrix) {
  BatchInput batch = make_small_batch();
  BatchEvaluator evaluator;
  BatchResult result;
  evaluator.evaluate(batch, result);

  json::Value view_query = build_view_query(batch, result, 2, "", false);
  const json::Value* ids = view_query.find("hit_target_ids");
  ASSERT_NE(ids, nullptr);
  ASSERT_EQ(ids->array.size(), 2u);
  EXPECT_EQ(ids->array[0].string, "T-0");
  EXPECT_EQ(ids->array[1].string, "T-2");
  const json::Value* first_hit = view_query.find("hits")->array[0].find("evidence");
  ASSERT_NE(first_hit, nullptr);
  EXPECT_FALSE(first_hit->array.empty());

  json::Value target_query = build_target_query(batch, result, 0, "");
  const json::Value* vector = target_query.find("result_vector");
  ASSERT_NE(vector, nullptr);
  EXPECT_EQ(vector->array.size(), batch.views.size());
  EXPECT_EQ(vector->array[0].boolean, true);
  EXPECT_EQ(vector->array[1].boolean, false);
  EXPECT_EQ(vector->array[2].boolean, true);

  json::Value one_target = build_view_query(batch, result, 3, "T-1", false);
  const json::Value* target = one_target.find("target");
  ASSERT_NE(target, nullptr);
  EXPECT_EQ(target->find("decision")->boolean, false);
}

TEST(ReconcileTest, ZeroDifferenceAndFirstMismatchLocation) {
  BatchInput batch = make_small_batch();
  BatchEvaluator evaluator;
  BatchResult result;
  evaluator.evaluate(batch, result);

  json::Value matching_reference = json::parse(R"JSON(
    {
      "schema": "nightpatrol-reference/v1",
      "judgments": {
        "target_results": [
          [true, false, true, true, true, true, true, true],
          [true, false, false, false, true, false, true, false],
          [true, false, true, false, false, true, false, true]
        ],
        "views": [
          {"view_index": 0, "hit_target_indices": [0, 1, 2]},
          {"view_index": 1, "hit_target_indices": []},
          {"view_index": 2, "hit_target_indices": [0, 2]},
          {"view_index": 3, "hit_target_indices": [0]},
          {"view_index": 4, "hit_target_indices": [0, 1]},
          {"view_index": 5, "hit_target_indices": [0, 2]},
          {"view_index": 6, "hit_target_indices": [0, 1]},
          {"view_index": 7, "hit_target_indices": [0, 2]}
        ]
      }
    }
  )JSON");

  ReconcileReport matching = build_reconcile_report(batch, result, json::Value{}, matching_reference);
  EXPECT_EQ(matching.exit_code, 0);
  EXPECT_EQ(matching.value.find("verdict_difference_count")->number, 0.0);

  json::Value mutated_reference = json::parse(R"JSON(
    {
      "judgments": {
        "target_results": [
          [false, false, true, true, true, true, true, true],
          [false, false, false, false, true, false, false, false],
          [true, false, true, false, false, true, true, true]
        ]
      }
    }
  )JSON");
  ReconcileReport mismatched = build_reconcile_report(batch, result, json::Value{}, mutated_reference);
  EXPECT_EQ(mismatched.exit_code, 3);
  const json::Value* first = mismatched.value.find("first_difference");
  ASSERT_NE(first, nullptr);
  EXPECT_EQ(first->find("target_id")->string, "T-0");
  EXPECT_EQ(first->find("view_id")->string, "V-TRUE");
  EXPECT_EQ(first->find("target_index")->number, 0.0);
  EXPECT_EQ(first->find("view_index")->number, 0.0);
}

TEST(JsonTest, ParsesUnicodeAndEscapes) {
  nightpatrol::json::Value value =
      nightpatrol::json::parse("{\"name\":\"夜间\\n巡查\",\"n\":12.5,\"ok\":true,\"items\":[1,2]}");
  EXPECT_EQ(value.find("name")->string, "夜间\n巡查");
  EXPECT_DOUBLE_EQ(value.find("n")->number, 12.5);
  EXPECT_TRUE(value.find("ok")->boolean);
  EXPECT_EQ(value.find("items")->array.size(), 2u);
}
