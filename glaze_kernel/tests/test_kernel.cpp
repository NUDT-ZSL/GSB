#include <cassert>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

#include "glaze/kernel.hpp"

using glaze::AnalysisResult;
using glaze::BatchAccount;
using glaze::GroupAccount;
using glaze::InputBatch;
using glaze::Options;
using glaze::u32;
using glaze::u64;

namespace {

InputBatch make_batch(u64 id, std::vector<u32> codes) {
    return InputBatch{id, std::move(codes)};
}

void check(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

const glaze::BatchAccount& find_batch(const AnalysisResult& result, u64 id) {
    for (const auto& batch : result.batches) {
        if (batch.batch_id == id) {
            return batch;
        }
    }
    throw std::runtime_error("missing batch " + std::to_string(id));
}

void test_identical_and_short_prefixes() {
    std::vector<InputBatch> input = {
        make_batch(3, {10, 1, 9}),
        make_batch(1, {10, 1, 2}),
        make_batch(2, {10, 1, 2}),
        make_batch(4, {20, 0, 0}),
    };
    AnalysisResult result = glaze::analyze_batches(std::move(input), Options{4});
    check(result.summary.batch_count == 4, "four batches");
    check(result.summary.group_count == 3, "identical pair stays together and short mismatch splits");

    check(result.batches[0].batch_id == 1, "identical anchor is smallest batch id");
    check(result.batches[0].sort_position == 1, "first sort position");
    check(result.batches[1].batch_id == 2, "identical duplicate follows stable id tie");
    check(result.batches[1].sort_position == 2, "second sort position");
    check(glaze::group_label(result.batches[0].group_index) ==
              glaze::group_label(result.batches[1].group_index),
          "same group");
    check(result.batches[0].group_lcp == 3, "identical LCP is full length");
    check(!result.batches[0].conflict.present, "identical anchor has no conflict");
    check(!result.batches[1].conflict.present, "identical duplicate has no anchor conflict");

    const auto& divergent = find_batch(result, 3);
    check(divergent.sort_position == 3, "short divergent batch rank");
    check(divergent.group_lcp == 3, "below-cutoff divergence forms a singleton group");
    check(!divergent.conflict.present, "singleton anchor has no batch conflict");
    check(divergent.group_conflict_position == glaze::kInvalidIndex,
          "singleton has no group conflict");

    const auto& other = find_batch(result, 4);
    check(other.group_index == 2, "unrelated sequence is own group");
    check(other.reduction.min_code == 0, "minimum includes zero");
    check(other.reduction.max_code == 20, "maximum");
    check(other.reduction.sum == 20, "sum");
}

void test_long_family_and_order_invariance() {
    std::vector<u32> trunk = {1, 2, 3, 4, 5, 6};
    std::vector<InputBatch> first = {
        make_batch(101, trunk),
        make_batch(102, [&] { auto codes = trunk; codes.push_back(100); return codes; }()),
        make_batch(103, [&] { auto codes = trunk; codes.push_back(101); return codes; }()),
        make_batch(104, [&] { auto codes = trunk; codes.push_back(100); return codes; }()),
        make_batch(201, {9, 9, 9}),
    };
    std::vector<InputBatch> reordered = {
        make_batch(201, {9, 9, 9}),
        make_batch(104, [&] { auto codes = trunk; codes.push_back(100); return codes; }()),
        make_batch(101, trunk),
        make_batch(103, [&] { auto codes = trunk; codes.push_back(101); return codes; }()),
        make_batch(102, [&] { auto codes = trunk; codes.push_back(100); return codes; }()),
    };

    AnalysisResult a = glaze::analyze_batches(std::move(first), Options{4});
    AnalysisResult b = glaze::analyze_batches(std::move(reordered), Options{4});
    check(a.summary.group_count == 2, "long prefix family plus unrelated group");
    check(a.groups[0].group_id == "PF-0001", "first canonical group id");
    check(a.groups[0].lcp == 6, "long family LCP");
    check(a.groups[0].batch_count == 4, "family has four batches");
    check(a.groups[0].exact_sequence_count == 3, "three distinct sequences");
    check(a.groups[0].duplicate_sequence_extra == 1, "one exact duplicate extra");
    check(a.groups[0].conflict.present, "family has group-level conflict at trunk end");
    check(a.groups[0].conflict.position == 6, "group conflict at index six");
    check(a.groups[0].conflict.sides.size() == 3, "end and two next-code states");
    check(a.groups[0].conflict.involved_batch_ids.size() == 4, "all family batches involved");

    for (u64 id : {101ULL, 102ULL, 103ULL, 104ULL, 201ULL}) {
        const BatchAccount& left = find_batch(a, id);
        const BatchAccount& right = find_batch(b, id);
        check(left.sort_position == right.sort_position, "order invariant sort position");
        check(left.group_index == right.group_index, "order invariant group");
        check(left.group_lcp == right.group_lcp, "order invariant LCP");
        check(left.conflict.present == right.conflict.present, "order invariant conflict presence");
        if (left.conflict.present) {
            check(left.conflict.position == right.conflict.position, "order invariant conflict pos");
            check(left.conflict.kind == right.conflict.kind, "order invariant conflict kind");
        }
        check(left.reduction.sum == right.reduction.sum, "order invariant reduction sum");
    }

    check(a.batches[0].batch_id == 101, "trunk-only sequence sorts before extended");
    check(a.batches[1].batch_id == 102, "code 100 variant with smaller id? actual IDs");
}

void test_prefix_chain_and_extremes() {
    std::vector<InputBatch> input = {
        make_batch(1, {0x7EEEE001U, 1, 2}),
        make_batch(2, {0x7EEEE001U, 1, 2, 3}),
        make_batch(3, {0x7EEEE001U, 1, 2, 3, 4}),
        make_batch(4, {0xFFFFFFFFU, 0}),
        make_batch(5, {0, 0xFFFFFFFFU}),
    };
    AnalysisResult result = glaze::analyze_batches(std::move(input), Options{4});
    check(result.summary.group_count == 3, "prefix chain and two swapped extremes form groups");
    const auto& chain_anchor = find_batch(result, 1);
    const GroupAccount& chain_group = result.groups[chain_anchor.group_index];
    check(chain_group.lcp == 3, "chain group LCP is shortest full length");
    check(chain_group.batch_count == 3, "chain count");
    const auto& shortest = find_batch(result, 1);
    check(!shortest.conflict.present, "lexicographic anchor is shortest chain member");
    const auto& middle = find_batch(result, 2);
    check(middle.conflict.present && middle.conflict.kind == "anchor_sequence_ended",
          "anchor ends before longer chain member");
}

void test_equal_length_code_mismatch() {
    std::vector<InputBatch> input = {
        make_batch(2, {1, 2, 3, 4, 101}),
        make_batch(1, {1, 2, 3, 4, 100}),
    };
    AnalysisResult result = glaze::analyze_batches(std::move(input), Options{4});
    check(result.summary.group_count == 1, "long shared prefix keeps one group");
    check(result.groups[0].lcp == 4, "group LCP is before divergent code");
    const auto& anchor = find_batch(result, 1);
    const auto& other = find_batch(result, 2);
    check(anchor.sort_position == 1, "lower code is canonical anchor");
    check(!anchor.conflict.present, "anchor itself has no conflict");
    check(other.conflict.present, "other batch has code mismatch");
    check(other.conflict.kind == "code_mismatch", "equal-length mismatch kind");
    check(other.conflict.position == 4, "mismatch zero-based position");
    check(other.conflict.ordinal == 5, "mismatch ordinal");
    check(other.conflict.batch_state.code == 101, "other code");
    check(other.conflict.anchor_state.code == 100, "anchor code");
    check(result.groups[0].conflict.present, "group conflict ledger exists");
    check(result.groups[0].conflict.sides.size() == 2, "two code states");
}

}  // namespace

int main() {
    try {
        test_identical_and_short_prefixes();
        test_long_family_and_order_invariance();
        test_prefix_chain_and_extremes();
        test_equal_length_code_mismatch();
        std::cout << "glaze_tests: all tests passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "glaze_tests failed: " << error.what() << '\n';
        return 1;
    }
}
