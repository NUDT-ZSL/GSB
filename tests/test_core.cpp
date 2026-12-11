#include "ink/json.hpp"
#include "ink/kernel.hpp"

#include <cstdint>
#include <cstring>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

namespace {

int failures = 0;

void check(bool condition, std::string_view message) {
    if (!condition) {
        std::cerr << "FAIL: " << message << '\n';
        ++failures;
    }
}

void put_u32(std::string& out, std::uint32_t value) {
    out.push_back(static_cast<char>(value & 0xff));
    out.push_back(static_cast<char>((value >> 8) & 0xff));
    out.push_back(static_cast<char>((value >> 16) & 0xff));
    out.push_back(static_cast<char>((value >> 24) & 0xff));
}

std::string frame(std::string_view payload) {
    std::string result;
    result.reserve(ink::kFrameHeaderSize + payload.size());
    result += ink::kMagic;
    put_u32(result, static_cast<std::uint32_t>(ink::kFrameHeaderSize + payload.size()));
    put_u32(result, static_cast<std::uint32_t>(payload.size()));
    put_u32(result, ink::crc32(payload));
    result += payload;
    return result;
}

std::string notification(std::string id, std::string params, int depth,
                         std::string ref = "null", std::string marker = "end") {
    return "{\"msg\":\"" + id +
           "\",\"print\":\"印张-测试\",\"order\":\"ORD-001\",\"declaredDepth\":" +
           std::to_string(depth) + ",\"params\":" + std::move(params) +
           ",\"ref\":" + std::move(ref) + ",\"marker\":\"" + marker + "\"}";
}

const ink::Notification* find(const ink::SessionResult& result,
                              std::string_view id) {
    for (const auto& notification : result.notifications) {
        if (notification.message_id == id) {
            return &notification;
        }
    }
    return nullptr;
}

bool same_core(const ink::Notification& left, const ink::Notification& right) {
    return left.sequence == right.sequence &&
           left.message_id == right.message_id &&
           left.print_id == right.print_id && left.order_id == right.order_id &&
           left.bytes.begin == right.bytes.begin &&
           left.bytes.end == right.bytes.end &&
           left.declared_depth == right.declared_depth &&
           left.actual_depth == right.actual_depth &&
           left.member_count == right.member_count &&
           left.expanded_value == right.expanded_value &&
           left.verdict == right.verdict &&
           left.reasons.size() == right.reasons.size();
}

void test_basic_chunk_equivalence() {
    const std::string stream =
        frame(notification("A1", "{\"名\":\"印张\\n甲\",\"n\":1}", 1)) +
        frame(notification("A2", "{\"nested\":{\"甲\":\"\\u5370\\u5f20\"}}", 2));

    const ink::SessionResult whole = ink::analyze_whole_file(stream, {});
    check(whole.notifications.size() == 2, "two notifications decoded");

    ink::Session chunked;
    for (char c : stream) {
        chunked.feed(std::string_view(&c, 1));
    }
    chunked.finish();
    check(chunked.result().notifications.size() == whole.notifications.size(),
          "bytewise notification count");
    for (std::size_t i = 0; i < whole.notifications.size(); ++i) {
        check(same_core(whole.notifications[i], chunked.result().notifications[i]),
              "bytewise core ledger match");
    }
}

void test_budgets_and_truncation() {
    const std::string deep =
        frame(notification("D1", "{\"a\":{\"b\":{\"c\":1}}}", 3));
    const std::string many =
        frame(notification("M1",
                           "{\"a\":1,\"b\":2,\"c\":3,\"d\":4,\"e\":5,\"f\":6}",
                           1));
    std::string stream = deep + many + frame(notification("T1", "{\"x\":1}", 1));
    stream.resize(stream.size() - 7);

    ink::Budgets budgets;
    budgets.max_depth = 2;
    budgets.max_members_per_object = 4;
    budgets.max_expanded_bytes = 16;
    const ink::SessionResult result = ink::analyze_whole_file(stream, budgets);
    check(result.notifications.size() == 3, "truncation is kept as a record");
    const ink::Notification* d1 = find(result, "D1");
    const ink::Notification* m1 = find(result, "M1");
    check(d1 != nullptr && !d1->budget_hits.empty(), "depth budget hit");
    check(m1 != nullptr && !m1->budget_hits.empty(), "member budget hit");
    const ink::Notification* t1 = find(result, "T1");
    check(t1 != nullptr && t1->truncated, "tail truncation rejected");
    check(t1 != nullptr && t1->verdict == ink::Verdict::ReturnForResend,
          "truncated notification returned");
}

void test_cycles_and_isolation() {
    const std::string stream =
        frame(notification("C1", "{\"x\":1}", 1, "\"C2\"")) +
        frame(notification("C2", "{\"y\":2}", 1, "\"C1\"")) +
        frame(notification("G1", "{}", 1));
    ink::Session session;
    session.feed(std::string_view(stream.data(), 37));
    session.feed(std::string_view(stream.data() + 37, stream.size() - 37));
    session.finish();

    const ink::SessionResult& result = session.result();
    const ink::Notification* c1 = find(result, "C1");
    const ink::Notification* c2 = find(result, "C2");
    const ink::Notification* g1 = find(result, "G1");
    check(c1 != nullptr && c1->on_cycle && c1->cycle_path.size() == 3,
          "first cycle member path");
    check(c2 != nullptr && c2->on_cycle && c2->cycle_path.size() == 3,
          "second cycle member path");
    check(g1 != nullptr && g1->verdict == ink::Verdict::DirectIngest,
          "good notification after cycle remains ingestible");
    check(g1 != nullptr && g1->shape == ink::Shape::EmptyParams,
          "empty params has explicit shape");
}

void test_duplicate_isolation() {
    const std::string stream =
        frame(notification("X", "{\"a\":1}", 1)) +
        frame(notification("X", "{\"b\":2}", 1)) +
        frame(notification("Y", "{\"c\":3}", 1));
    const ink::SessionResult result = ink::analyze_whole_file(stream, {});
    check(result.notifications.size() == 3, "duplicate records retained");
    check(result.summary.duplicate_id == 2, "both duplicate ids marked");
    const ink::Notification* y = find(result, "Y");
    check(y != nullptr && y->verdict == ink::Verdict::DirectIngest,
          "unrelated record not cascaded");
}

void test_independent_budgets_and_malformed_isolation() {
    std::string members = "{";
    for (int i = 0; i < 8; ++i) {
        if (i != 0) {
            members += ',';
        }
        members += "\"m" + std::to_string(i) + "\":\"印张超限超限超限超限\"";
    }
    members += '}';
    const std::string deep = "{\"a\":{\"b\":" + members + "}}";
    const std::string mixed = frame(notification("B1", deep, 3));
    const std::string malformed =
        frame("{\"msg\":\"BAD\",\"print\":\"印张\",\"order\":\"O\","
              "\"declaredDepth\":1,\"params\":{},\"ref\":null,\"marker\":\"end\"");
    const std::string mismatch =
        frame(notification("D2", "{\"a\":{\"b\":1}}", 1));
    const std::string good = frame(notification("G2", "{\"x\":1}", 1));

    ink::Budgets budgets;
    budgets.max_depth = 2;
    budgets.max_members_per_object = 3;
    budgets.max_expanded_bytes = 40;
    const ink::SessionResult result =
        ink::analyze_whole_file(mixed + malformed + mismatch + good, budgets);
    const ink::Notification* b1 = find(result, "B1");
    check(b1 != nullptr && b1->budget_hits.size() >= 3,
          "all independent budget classes are retained");
    bool depth = false;
    bool member = false;
    bool volume = false;
    if (b1 != nullptr) {
        for (const auto& hit : b1->budget_hits) {
            depth = depth || hit.category == "depth_budget";
            member = member || hit.category == "member_budget";
            volume = volume || hit.category == "volume_budget";
        }
    }
    check(depth && member && volume, "depth/member/volume all reported");

    const ink::Notification* bad = find(result, "BAD");
    const ink::Notification* d2 = find(result, "D2");
    const ink::Notification* g2 = find(result, "G2");
    check(bad != nullptr && bad->malformed, "missing closing brace rejected");
    check(d2 != nullptr && d2->verdict == ink::Verdict::ReturnForResend,
          "declared depth mismatch rejected");
    check(g2 != nullptr && g2->verdict == ink::Verdict::DirectIngest,
          "malformed neighbour is isolated");
}

}  // namespace

int main() {
    test_basic_chunk_equivalence();
    test_budgets_and_truncation();
    test_cycles_and_isolation();
    test_duplicate_isolation();
    test_independent_budgets_and_malformed_isolation();
    if (failures != 0) {
        std::cerr << failures << " test(s) failed\n";
        return 1;
    }
    std::cout << "all core tests passed\n";
    return 0;
}
