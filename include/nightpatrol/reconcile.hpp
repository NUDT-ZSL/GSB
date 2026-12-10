#pragma once

#include <string>

#include "nightpatrol/evaluator.hpp"
#include "nightpatrol/json.hpp"
#include "nightpatrol/model.hpp"

namespace nightpatrol {

struct ReconcileReport {
  json::Value value;
  int exit_code = 0;
};

ReconcileReport build_reconcile_report(const BatchInput& main_batch,
                                       const BatchResult& actual,
                                       const json::Value& main_json,
                                       const json::Value& reference);

}  // namespace nightpatrol
