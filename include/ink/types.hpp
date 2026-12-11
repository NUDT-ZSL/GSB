#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

namespace ink {

constexpr std::string_view kSchema = "inkernel-ledger/v1";
constexpr std::string_view kMagic = "INK1";
constexpr std::size_t kFrameHeaderSize = 16;

class TextArena {
public:
    TextArena();
    TextArena(TextArena&&) noexcept = default;
    TextArena& operator=(TextArena&&) noexcept = default;
    TextArena(const TextArena&) = delete;
    TextArena& operator=(const TextArena&) = delete;

    std::string_view store(std::string_view value);

private:
    static constexpr std::size_t kFirstBlockBytes = 32 * 1024 * 1024;
    static constexpr std::size_t kBlockBytes = 4 * 1024 * 1024;

    void allocate_block(std::size_t bytes);

    std::vector<std::unique_ptr<char[]>> blocks_;
    std::size_t current_block_ = 0;
    std::size_t current_capacity_ = 0;
    std::size_t used_ = 0;
};

struct Budgets {
    std::uint32_t max_depth = 12;
    std::uint32_t max_members_per_object = 24;
    std::uint64_t max_expanded_bytes = 4096;
    std::uint32_t max_frame_bytes = 256 * 1024;
};

struct ByteRange {
    std::uint64_t begin = 0;
    std::uint64_t end = 0;
};

struct BudgetHit {
    std::string category;
    std::uint32_t level = 0;
    std::uint64_t byte_position = 0;
};

struct Reason {
    std::string category;
    std::uint32_t level = 0;
    ByteRange byte_range;
    std::string detail;
};

enum class Verdict {
    DirectIngest,
    ReturnForResend,
};

enum class Shape {
    Normal,
    EmptyParams,
    SingleMember,
};

struct Notification {
    std::uint64_t sequence = 0;
    ByteRange bytes;
    std::string_view message_id;
    std::string_view print_id;
    std::string_view order_id;
    std::uint32_t declared_depth = 0;
    std::uint32_t actual_depth = 0;
    std::uint64_t member_count = 0;
    std::uint32_t max_members_per_object = 0;
    std::string_view expanded_value;
    std::uint64_t expanded_bytes = 0;
    std::string_view marker;
    bool has_ref = false;
    std::string_view ref;
    std::vector<BudgetHit> budget_hits;
    bool on_cycle = false;
    bool reaches_cycle = false;
    std::vector<std::string> cycle_path;
    bool duplicate_id = false;
    bool truncated = false;
    bool malformed = false;
    Shape shape = Shape::Normal;
    Verdict verdict = Verdict::DirectIngest;
    std::vector<Reason> reasons;
};

struct ChunkMetric {
    std::uint64_t index = 0;
    std::uint64_t bytes = 0;
    std::uint64_t completed_notifications = 0;
    std::uint64_t duration_ns = 0;
};

struct Summary {
    std::uint64_t stream_bytes = 0;
    std::uint64_t notification_count = 0;
    std::uint64_t direct_ingest = 0;
    std::uint64_t return_for_resend = 0;
    std::uint64_t truncated = 0;
    std::uint64_t malformed = 0;
    std::uint64_t duplicate_id = 0;
    std::uint64_t on_cycle = 0;
    std::uint64_t reaches_cycle = 0;
    std::uint64_t depth_budget_hits = 0;
    std::uint64_t member_budget_hits = 0;
    std::uint64_t volume_budget_hits = 0;
    std::uint64_t declared_depth_mismatch = 0;
    std::uint64_t empty_params = 0;
    std::uint64_t single_member = 0;
};

struct ChunkStats {
    std::uint64_t chunks = 0;
    std::uint64_t p50_ns = 0;
    std::uint64_t p99_ns = 0;
    std::uint64_t max_ns = 0;
};

struct SessionResult {
    SessionResult() = default;
    SessionResult(SessionResult&&) noexcept = default;
    SessionResult& operator=(SessionResult&&) noexcept = default;
    SessionResult(const SessionResult&) = delete;
    SessionResult& operator=(const SessionResult&) = delete;

    Budgets budgets;
    TextArena text_arena;
    std::vector<Notification> notifications;
    Summary summary;
    std::vector<ChunkMetric> chunk_metrics;
    ChunkStats chunk_stats;
    std::uint64_t elapsed_ns = 0;
    std::uint64_t peak_rss_kib = 0;
    bool finished = false;
};

std::string_view verdict_name(Verdict verdict);
std::string_view shape_name(Shape shape);
std::uint64_t peak_rss_kib();
std::uint64_t monotonic_ns();

}  // namespace ink
