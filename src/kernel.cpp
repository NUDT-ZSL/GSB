#include "ink/kernel.hpp"

#include "ink/json.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <string_view>

namespace ink {

TextArena::TextArena() {
    allocate_block(kFirstBlockBytes);
}

void TextArena::allocate_block(std::size_t bytes) {
    auto block = std::make_unique<char[]>(bytes);
    std::memset(block.get(), 0, bytes);
    blocks_.push_back(std::move(block));
    current_block_ = blocks_.size() - 1;
    current_capacity_ = bytes;
    used_ = 0;
}

std::string_view TextArena::store(std::string_view value) {
    if (value.empty()) {
        return {};
    }
    if (used_ + value.size() > current_capacity_) {
        allocate_block(std::max(kBlockBytes, value.size()));
    }
    char* destination = blocks_[current_block_].get() + used_;
    std::memcpy(destination, value.data(), value.size());
    const std::string_view result(destination, value.size());
    used_ += value.size();
    return result;
}

namespace {

enum RefState : std::uint8_t {
    RefUnknown = 0,
    RefNoCycle = 1,
    RefOnCycle = 2,
    RefReachesCycle = 3,
};

std::uint32_t read_u32_le(const char* bytes) {
    return static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[0])) |
           (static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[1])) << 8U) |
           (static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[2])) << 16U) |
           (static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[3])) << 24U);
}

std::string reason_detail(const BudgetHit& hit) {
    if (hit.category == "depth_budget") {
        return "depth budget exceeded at parameter nesting level " +
               std::to_string(hit.level);
    }
    if (hit.category == "member_budget") {
        return "member budget exceeded for one object at level " +
               std::to_string(hit.level);
    }
    if (hit.category == "volume_budget") {
        return "cumulative expanded-value budget exceeded at level " +
               std::to_string(hit.level);
    }
    return hit.category;
}

}  // namespace

std::string_view verdict_name(Verdict verdict) {
    return verdict == Verdict::DirectIngest ? "direct_ingest" : "return_for_resend";
}

std::string_view shape_name(Shape shape) {
    switch (shape) {
        case Shape::EmptyParams:
            return "empty_params";
        case Shape::SingleMember:
            return "single_member";
        case Shape::Normal:
        default:
            return "normal";
    }
}

std::uint64_t peak_rss_kib() {
    std::FILE* status = std::fopen("/proc/self/status", "r");
    if (status == nullptr) {
        return 0;
    }
    char line[256];
    std::uint64_t value = 0;
    while (std::fgets(line, sizeof(line), status) != nullptr) {
        if (std::strncmp(line, "VmHWM:", 6) == 0) {
            unsigned long long parsed = 0;
            if (std::sscanf(line + 6, "%llu", &parsed) == 1) {
                value = static_cast<std::uint64_t>(parsed);
            }
            break;
        }
    }
    std::fclose(status);
    return value;
}

std::uint64_t monotonic_ns() {
    const auto now = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count());
}

Session::Session(Budgets budgets, bool collect_chunk_metrics)
    : budgets_(budgets),
      collect_chunk_metrics_(collect_chunk_metrics),
      chunk_histogram_(300'001, 0) {
    result_.budgets = budgets_;
}

void Session::feed(std::string_view chunk) {
    const std::uint64_t start = monotonic_ns();
    const std::uint64_t before = next_sequence_;
    stream_bytes_seen_ += chunk.size();
    compact_pending();
    pending_.append(chunk.data(), chunk.size());
    consume_available(false);
    const std::uint64_t finish = monotonic_ns();
    const std::uint64_t duration = finish - start;
    note_chunk_duration(duration);
    if (collect_chunk_metrics_) {
        result_.chunk_metrics.push_back(
            {result_.chunk_metrics.size(), static_cast<std::uint64_t>(chunk.size()),
             next_sequence_ - before, duration});
    }
}

void Session::feed_owned(std::string&& chunk) {
    const std::uint64_t start = monotonic_ns();
    const std::uint64_t before = next_sequence_;
    const std::uint64_t chunk_bytes = chunk.size();
    stream_bytes_seen_ += chunk_bytes;
    compact_pending();
    if (pending_.empty()) {
        pending_ = std::move(chunk);
        pending_pos_ = 0;
    } else {
        pending_.append(chunk.data(), chunk.size());
    }
    consume_available(false);
    const std::uint64_t finish = monotonic_ns();
    const std::uint64_t duration = finish - start;
    note_chunk_duration(duration);
    if (collect_chunk_metrics_) {
        result_.chunk_metrics.push_back(
            {result_.chunk_metrics.size(), chunk_bytes, next_sequence_ - before,
             duration});
    }
}

void Session::reserve_notifications(std::size_t count) {
    result_.notifications.reserve(count);
    ref_state_.reserve(count);
    walk_stamp_.reserve(count);
    walk_pos_.reserve(count);
}

void Session::note_chunk_duration(std::uint64_t duration_ns) {
    ++result_.chunk_stats.chunks;
    chunk_max_ns_ = std::max(chunk_max_ns_, duration_ns);
    const std::uint64_t micros = duration_ns / 1000;
    if (micros < chunk_histogram_.size()) {
        ++chunk_histogram_[static_cast<std::size_t>(micros)];
    }
}

void Session::finish() {
    if (result_.finished) {
        return;
    }
    consume_available(true);
    finalize_duplicates();
    finalize_graph();
    finalize_reasons();
    result_.finished = true;
    result_.peak_rss_kib = peak_rss_kib();
    compute_summary();
    compute_chunk_stats();
}

std::size_t Session::available_size() const {
    return pending_.size() - pending_pos_;
}

const char* Session::available_data() const {
    return pending_.data() + pending_pos_;
}

void Session::consume_prefix(std::size_t count) {
    const std::size_t remaining = available_size();
    count = std::min(count, remaining);
    pending_pos_ += count;
    consumed_offset_ += count;
    if (pending_pos_ == pending_.size()) {
        pending_.clear();
        pending_pos_ = 0;
    }
}

void Session::compact_pending() {
    if (pending_pos_ == 0) {
        return;
    }
    if (pending_pos_ == pending_.size()) {
        pending_.clear();
        pending_pos_ = 0;
        return;
    }
    if (pending_pos_ >= 256 * 1024 && pending_pos_ * 2 >= pending_.size()) {
        pending_.erase(0, pending_pos_);
        pending_pos_ = 0;
    }
}

bool Session::frame_candidate_valid(std::size_t offset, std::size_t& total,
                                    std::uint32_t& payload_len) const {
    const std::size_t size = available_size();
    if (offset > size || size - offset < kFrameHeaderSize) {
        return false;
    }
    const char* base = available_data() + offset;
    if (std::memcmp(base, kMagic.data(), kMagic.size()) != 0) {
        return false;
    }
    const std::uint32_t frame_total = read_u32_le(base + 4);
    const std::uint32_t payload = read_u32_le(base + 8);
    if (frame_total < kFrameHeaderSize ||
        payload != frame_total - kFrameHeaderSize ||
        frame_total > budgets_.max_frame_bytes) {
        return false;
    }
    if (size - offset < frame_total) {
        return false;
    }
    const std::string_view body(base + kFrameHeaderSize, payload);
    if (body.empty() || body.front() != '{') {
        return false;
    }
    const std::uint32_t expected_crc = read_u32_le(base + 12);
    if (crc32(body) != expected_crc) {
        return false;
    }
    total = frame_total;
    payload_len = payload;
    return true;
}

bool Session::find_valid_candidate(std::size_t from, std::size_t& candidate_offset,
                                   std::size_t& candidate_total) const {
    const std::size_t size = available_size();
    if (from >= size) {
        return false;
    }
    std::size_t search = from;
    const char* data = available_data();
    while (search < size) {
        const void* found = std::memchr(data + search, kMagic.front(), size - search);
        if (found == nullptr) {
            return false;
        }
        const std::size_t offset = static_cast<const char*>(found) - data;
        if (offset + kMagic.size() <= size &&
            std::memcmp(data + offset, kMagic.data(), kMagic.size()) == 0) {
            std::size_t total = 0;
            std::uint32_t payload = 0;
            if (frame_candidate_valid(offset, total, payload)) {
                candidate_offset = offset;
                candidate_total = total;
                return true;
            }
        }
        search = offset + 1;
    }
    return false;
}

bool Session::has_plausible_magic_after(std::size_t from) const {
    const std::size_t size = available_size();
    const char* data = available_data();
    std::size_t search = from;
    while (search < size) {
        const void* found = std::memchr(data + search, kMagic.front(), size - search);
        if (found == nullptr) {
            return false;
        }
        const std::size_t offset = static_cast<const char*>(found) - data;
        if (offset + kMagic.size() > size) {
            return std::memcmp(data + offset, kMagic.data(), size - offset) == 0;
        }
        if (std::memcmp(data + offset, kMagic.data(), kMagic.size()) != 0) {
            search = offset + 1;
            continue;
        }
        if (offset + kFrameHeaderSize > size) {
            return true;
        }
        const std::uint32_t total = read_u32_le(data + offset + 4);
        const std::uint32_t payload = read_u32_le(data + offset + 8);
        if (total >= kFrameHeaderSize && total <= budgets_.max_frame_bytes &&
            payload == total - kFrameHeaderSize) {
            return true;
        }
        search = offset + 1;
    }
    return false;
}

void Session::consume_available(bool at_eof) {
    while (available_size() > 0) {
        const std::size_t size = available_size();
        const char* data = available_data();
        if (size < kMagic.size()) {
            if (at_eof) {
                record_malformed({consumed_offset_, consumed_offset_ + size},
                                 "malformed_frame", "trailing bytes shorter than frame magic");
                consume_prefix(size);
            }
            return;
        }

        if (std::memcmp(data, kMagic.data(), kMagic.size()) != 0) {
            std::size_t candidate = 0;
            std::size_t candidate_total = 0;
            if (find_valid_candidate(1, candidate, candidate_total)) {
                record_malformed({consumed_offset_, consumed_offset_ + candidate},
                                 "malformed_frame",
                                 "bytes before next valid frame were skipped");
                consume_prefix(candidate);
                continue;
            }
            if (!at_eof) {
                const std::size_t keep =
                    std::min<std::size_t>(kMagic.size() - 1, size);
                const std::size_t discard = size - keep;
                if (discard == 0) {
                    return;
                }
                record_malformed({consumed_offset_, consumed_offset_ + discard},
                                 "malformed_frame",
                                 "bytes outside a framed notification were skipped");
                consume_prefix(discard);
                return;
            }
            record_malformed(
                {consumed_offset_, consumed_offset_ + size},
                "malformed_frame",
                "stream tail is not a framed notification");
            consume_prefix(size);
            return;
        }

        if (size < kFrameHeaderSize) {
            if (at_eof) {
                record_truncated({consumed_offset_, consumed_offset_ + size});
                consume_prefix(size);
            }
            return;
        }

        const std::uint32_t total = read_u32_le(data + 4);
        const std::uint32_t payload_len = read_u32_le(data + 8);
        const bool plausible =
            total >= kFrameHeaderSize && total <= budgets_.max_frame_bytes &&
            payload_len == total - kFrameHeaderSize;

        if (!plausible) {
            std::size_t candidate = 0;
            std::size_t candidate_total = 0;
            if (find_valid_candidate(1, candidate, candidate_total)) {
                record_malformed(
                    {consumed_offset_, consumed_offset_ + candidate},
                    "malformed_frame",
                    "invalid frame length; resynchronised at next valid frame");
                consume_prefix(candidate);
                continue;
            }
            const std::size_t discard = at_eof ? size : kFrameHeaderSize;
            record_malformed(
                {consumed_offset_, consumed_offset_ + discard},
                "malformed_frame",
                "invalid frame length header");
            consume_prefix(discard);
            continue;
        }

        if (size < total) {
            if (at_eof) {
                std::size_t candidate = 0;
                std::size_t candidate_total = 0;
                if (find_valid_candidate(1, candidate, candidate_total)) {
                    record_truncated(
                        {consumed_offset_, consumed_offset_ + candidate});
                    consume_prefix(candidate);
                    continue;
                }
                record_truncated({consumed_offset_, consumed_offset_ + size});
                consume_prefix(size);
            }
            return;
        }

        std::size_t valid_total = 0;
        std::uint32_t valid_payload = 0;
        if (frame_candidate_valid(0, valid_total, valid_payload)) {
            const std::string_view body(available_data() + kFrameHeaderSize,
                                        valid_payload);
            const ByteRange range{consumed_offset_, consumed_offset_ + valid_total};
            process_payload(range, body);
            consume_prefix(valid_total);
            continue;
        }

        std::size_t candidate = 0;
        std::size_t candidate_total = 0;
        if (find_valid_candidate(1, candidate, candidate_total)) {
            if (candidate < total) {
                record_truncated({consumed_offset_, consumed_offset_ + candidate});
            } else {
                record_malformed(
                    {consumed_offset_, consumed_offset_ + total},
                    "malformed_frame",
                    "frame CRC mismatch");
            }
            consume_prefix(candidate);
            continue;
        }

        if (at_eof) {
            record_truncated({consumed_offset_, consumed_offset_ + size});
            consume_prefix(size);
            return;
        }

        if (!at_eof && has_plausible_magic_after(1)) {
            return;
        }

        record_malformed({consumed_offset_, consumed_offset_ + total},
                         "malformed_frame",
                         "frame CRC mismatch");
        consume_prefix(total);
    }
}

void Session::record_malformed(ByteRange range, std::string category,
                               std::string detail, std::uint32_t level) {
    Notification notification;
    notification.sequence = next_sequence_++;
    notification.bytes = range;
    notification.malformed = true;
    notification.verdict = Verdict::ReturnForResend;
    const std::size_t size = available_size();
    const char* data = available_data();
    if (size >= kFrameHeaderSize &&
        std::memcmp(data, kMagic.data(), kMagic.size()) == 0) {
        const std::uint32_t payload_length = read_u32_le(data + 8);
        if (payload_length <= size - kFrameHeaderSize &&
            payload_length > 0 && data[kFrameHeaderSize] == '{') {
            const std::string_view body(data + kFrameHeaderSize, payload_length);
            JsonParseContext context{budgets_, range.begin + kFrameHeaderSize, body};
            ParsedNotification parsed = parse_notification(context);
            if (!parsed.message_id.empty()) {
                notification.message_id =
                    result_.text_arena.store(parsed.message_id);
            }
            if (!parsed.print_id.empty()) {
                notification.print_id = result_.text_arena.store(parsed.print_id);
            }
            if (!parsed.order_id.empty()) {
                notification.order_id = result_.text_arena.store(parsed.order_id);
            }
            notification.declared_depth = parsed.declared_depth;
            notification.actual_depth = parsed.actual_depth;
        }
    }
    notification.reasons.push_back(
        {std::move(category), level, range, std::move(detail)});
    add_notification(std::move(notification));
}

void Session::record_truncated(ByteRange range) {
    Notification notification;
    notification.sequence = next_sequence_++;
    notification.bytes = range;
    notification.truncated = true;
    notification.verdict = Verdict::ReturnForResend;

    const std::size_t size = available_size();
    const char* data = available_data();
    if (size >= kFrameHeaderSize &&
        std::memcmp(data, kMagic.data(), kMagic.size()) == 0) {
        const std::uint64_t available_range =
            range.end > range.begin + kFrameHeaderSize
                ? range.end - (range.begin + kFrameHeaderSize)
                : 0;
        const std::string_view partial_body(
            data + kFrameHeaderSize,
            std::min<std::size_t>(
                {size - kFrameHeaderSize,
                 static_cast<std::size_t>(available_range),
                 static_cast<std::size_t>(read_u32_le(data + 8))}));
        JsonParseContext context{budgets_, range.begin + kFrameHeaderSize, partial_body};
        ParsedNotification parsed = parse_notification(context);
        if (!parsed.message_id.empty()) {
            notification.message_id = result_.text_arena.store(parsed.message_id);
        }
        if (!parsed.print_id.empty()) {
            notification.print_id = result_.text_arena.store(parsed.print_id);
        }
        if (!parsed.order_id.empty()) {
            notification.order_id = result_.text_arena.store(parsed.order_id);
        }
        notification.declared_depth = parsed.declared_depth;
        notification.actual_depth = parsed.actual_depth;
    }

    notification.reasons.push_back(
        {"truncated", notification.declared_depth, range,
         "notification was cut before its complete frame arrived"});
    add_notification(std::move(notification));
}

void Session::process_payload(ByteRange range, std::string_view payload) {
    JsonParseContext context{budgets_, range.begin + kFrameHeaderSize, payload};
    ParsedNotification parsed = parse_notification(context);

    Notification notification;
    notification.sequence = next_sequence_++;
    notification.bytes = range;
    notification.message_id = result_.text_arena.store(parsed.message_id);
    notification.print_id = result_.text_arena.store(parsed.print_id);
    notification.order_id = result_.text_arena.store(parsed.order_id);
    notification.declared_depth = parsed.declared_depth;
    notification.actual_depth = parsed.actual_depth;
    notification.member_count = parsed.member_count;
    notification.max_members_per_object = parsed.max_members_per_object;
    notification.expanded_value = result_.text_arena.store(parsed.expanded_value);
    notification.expanded_bytes = parsed.expanded_bytes;
    notification.marker = result_.text_arena.store(parsed.marker);
    notification.has_ref = parsed.has_ref;
    if (!parsed.ref.empty()) {
        notification.ref = result_.text_arena.store(parsed.ref);
    }
    notification.budget_hits = std::move(parsed.budget_hits);
    notification.shape = parsed.shape;
    notification.malformed = !parsed.ok;
    if (!parsed.ok) {
        notification.verdict = Verdict::ReturnForResend;
        notification.reasons.push_back(
            {"malformed_json", parsed.error_level,
             {range.begin + kFrameHeaderSize + parsed.error_payload_offset,
              range.begin + kFrameHeaderSize + parsed.error_payload_offset + 1},
             parsed.error});
        add_notification(std::move(notification));
        return;
    }

    if (parsed.actual_depth != parsed.declared_depth) {
        notification.reasons.push_back(
            {"declared_depth_mismatch", parsed.actual_depth, range,
             "declaredDepth=" + std::to_string(parsed.declared_depth) +
                 ", actual=" + std::to_string(parsed.actual_depth)});
    }
    if (parsed.marker != "end") {
        notification.verdict = Verdict::ReturnForResend;
        notification.reasons.push_back(
            {"cancelled", 0, range,
             parsed.marker == "cancel" ? "sender marked this notification as cancelled"
                                       : "missing or unknown end marker"});
    }

    Notification stored = std::move(notification);
    const std::size_t index = result_.notifications.size();
    add_notification(std::move(stored));
    index_message(result_.notifications[index], index);

    if (result_.notifications[index].has_ref &&
        !result_.notifications[index].ref.empty()) {
        reverse_refs_[result_.notifications[index].ref].push_back(index);
    }

    if (result_.notifications[index].has_ref &&
        !result_.notifications[index].ref.empty() &&
        message_to_first_.contains(result_.notifications[index].ref)) {
        resolve_reference_chain(index);
    }

    const auto incoming = reverse_refs_.find(result_.notifications[index].message_id);
    if (incoming != reverse_refs_.end()) {
        for (const std::size_t predecessor : incoming->second) {
            if (predecessor < result_.notifications.size() &&
                result_.notifications[predecessor].has_ref &&
                message_to_first_.contains(result_.notifications[predecessor].ref)) {
                resolve_reference_chain(predecessor);
            }
        }
    }
}

void Session::add_notification(Notification notification) {
    result_.notifications.push_back(std::move(notification));
    const std::size_t size = result_.notifications.size();
    if (ref_state_.size() < size) {
        ref_state_.resize(size, RefUnknown);
        walk_stamp_.resize(size, 0);
        walk_pos_.resize(size, 0);
    }
}

void Session::index_message(const Notification& notification, std::size_t index) {
    if (notification.message_id.empty()) {
        return;
    }
    message_to_all_[notification.message_id].push_back(index);
    message_to_first_.try_emplace(notification.message_id, index);
}

void Session::mark_cycle(const std::vector<std::size_t>& ring) {
    if (ring.empty()) {
        return;
    }
    for (std::size_t pos = 0; pos < ring.size(); ++pos) {
        const std::size_t index = ring[pos];
        if (index >= result_.notifications.size()) {
            continue;
        }
        std::vector<std::string> path;
        path.reserve(ring.size() + 1);
        for (std::size_t step = 0; step <= ring.size(); ++step) {
            const std::size_t at = ring[(pos + step) % ring.size()];
            path.emplace_back(result_.notifications[at].message_id);
        }
        result_.notifications[index].on_cycle = true;
        result_.notifications[index].reaches_cycle = true;
        result_.notifications[index].cycle_path = std::move(path);
        ref_state_[index] = RefOnCycle;
        cycle_members_[result_.notifications[index].message_id] = index;
    }
}

void Session::mark_reaches_cycle(std::size_t index,
                                 const std::vector<std::string>& path,
                                 std::string_view entry) {
    if (index >= result_.notifications.size()) {
        return;
    }
    Notification& notification = result_.notifications[index];
    notification.on_cycle = false;
    notification.reaches_cycle = true;
    notification.cycle_path.clear();
    if (!notification.message_id.empty()) {
        notification.cycle_path.emplace_back(notification.message_id);
    }
    for (const std::string& id : path) {
        if (notification.cycle_path.empty() || notification.cycle_path.back() != id) {
            notification.cycle_path.push_back(id);
        }
    }
    if (notification.cycle_path.empty() ||
        notification.cycle_path.back() != std::string(entry)) {
        notification.cycle_path.push_back(std::string(entry));
    }
    ref_state_[index] = RefReachesCycle;
}

void Session::resolve_reference_chain(std::size_t start) {
    if (start >= result_.notifications.size()) {
        return;
    }
    if (ref_state_[start] == RefOnCycle || ref_state_[start] == RefReachesCycle ||
        ref_state_[start] == RefNoCycle) {
        return;
    }

    ++current_stamp_;
    if (current_stamp_ == 0) {
        std::fill(walk_stamp_.begin(), walk_stamp_.end(), 0);
        current_stamp_ = 1;
    }

    std::vector<std::size_t> path;
    std::size_t current = start;
    while (true) {
        if (current >= result_.notifications.size()) {
            for (std::size_t node : path) {
                ref_state_[node] = RefUnknown;
            }
            return;
        }
        if (walk_stamp_[current] == current_stamp_) {
            const std::size_t cycle_start = walk_pos_[current];
            std::vector<std::size_t> ring(path.begin() + static_cast<std::ptrdiff_t>(cycle_start),
                                          path.end());
            mark_cycle(ring);
            if (cycle_start > 0) {
                const std::vector<std::string>& cycle_path =
                    result_.notifications[ring.front()].cycle_path;
                for (std::size_t i = 0; i < cycle_start; ++i) {
                    mark_reaches_cycle(path[i], cycle_path,
                                       result_.notifications[ring.front()].message_id);
                }
            }
            return;
        }

        const std::uint8_t state = ref_state_[current];
        if (state == RefOnCycle || state == RefReachesCycle) {
            for (std::size_t node : path) {
                mark_reaches_cycle(
                    node, result_.notifications[current].cycle_path,
                    result_.notifications[current].message_id);
            }
            return;
        }
        if (state == RefNoCycle) {
            for (std::size_t node : path) {
                ref_state_[node] = RefNoCycle;
            }
            return;
        }

        walk_stamp_[current] = current_stamp_;
        walk_pos_[current] = static_cast<std::uint32_t>(path.size());
        path.push_back(current);

        const Notification& notification = result_.notifications[current];
        if (!notification.has_ref || notification.ref.empty()) {
            for (std::size_t node : path) {
                ref_state_[node] = RefNoCycle;
            }
            return;
        }
        const auto target = message_to_first_.find(notification.ref);
        if (target == message_to_first_.end()) {
            return;
        }
        current = target->second;
    }
}

void Session::finalize_duplicates() {
    for (const auto& [id, indices] : message_to_all_) {
        (void)id;
        if (indices.size() <= 1) {
            continue;
        }
        for (const std::size_t index : indices) {
            if (index < result_.notifications.size()) {
                result_.notifications[index].duplicate_id = true;
            }
        }
    }
}

void Session::finalize_graph() {
    for (std::size_t index = 0; index < result_.notifications.size(); ++index) {
        if (result_.notifications[index].malformed ||
            result_.notifications[index].truncated) {
            continue;
        }
        if (!result_.notifications[index].has_ref ||
            result_.notifications[index].ref.empty()) {
            ref_state_[index] = RefNoCycle;
            continue;
        }
        resolve_reference_chain(index);
    }
}

void Session::finalize_reasons() {
    for (Notification& notification : result_.notifications) {
        if (notification.truncated || notification.malformed) {
            notification.verdict = Verdict::ReturnForResend;
            continue;
        }

        for (const BudgetHit& hit : notification.budget_hits) {
            notification.reasons.push_back(
                {hit.category, hit.level,
                 {hit.byte_position, hit.byte_position + 1}, reason_detail(hit)});
        }

        if (notification.duplicate_id) {
            notification.reasons.push_back(
                {"duplicate_message_id", 0, notification.bytes,
                 "message identifier occurs more than once in this stream"});
        }

        if (notification.has_ref && !notification.ref.empty() &&
            !message_to_first_.contains(notification.ref)) {
            notification.reasons.push_back(
                {"unknown_reference", 0, notification.bytes,
                 "referenced message " + std::string(notification.ref) +
                     " is absent or incomplete"});
        }

        if (notification.on_cycle) {
            notification.reasons.push_back(
                {"cycle_reference", 1, notification.bytes,
                 "notification participates in a reference cycle"});
        } else if (notification.reaches_cycle) {
            notification.reasons.push_back(
                {"cycle_reference", 1, notification.bytes,
                 "notification expansion reaches a reference cycle"});
        }

        notification.verdict = notification.reasons.empty()
                                   ? Verdict::DirectIngest
                                   : Verdict::ReturnForResend;
    }
}

void Session::compute_summary() {
    Summary summary;
    summary.stream_bytes = stream_bytes_seen_;
    summary.notification_count = result_.notifications.size();
    for (const Notification& notification : result_.notifications) {
        if (notification.verdict == Verdict::DirectIngest) {
            ++summary.direct_ingest;
        } else {
            ++summary.return_for_resend;
        }
        summary.truncated += notification.truncated ? 1 : 0;
        summary.malformed += notification.malformed ? 1 : 0;
        summary.duplicate_id += notification.duplicate_id ? 1 : 0;
        summary.on_cycle += notification.on_cycle ? 1 : 0;
        summary.reaches_cycle += notification.reaches_cycle ? 1 : 0;
        summary.empty_params += notification.shape == Shape::EmptyParams ? 1 : 0;
        summary.single_member += notification.shape == Shape::SingleMember ? 1 : 0;
        for (const Reason& reason : notification.reasons) {
            if (reason.category == "depth_budget") {
                ++summary.depth_budget_hits;
            } else if (reason.category == "member_budget") {
                ++summary.member_budget_hits;
            } else if (reason.category == "volume_budget") {
                ++summary.volume_budget_hits;
            } else if (reason.category == "declared_depth_mismatch") {
                ++summary.declared_depth_mismatch;
            }
        }
    }
    result_.summary = summary;
}

void Session::compute_chunk_stats() {
    const std::uint64_t total = result_.chunk_stats.chunks;
    if (total == 0) {
        return;
    }
    const auto value_at = [&](double p) -> std::uint64_t {
        const std::uint64_t rank = static_cast<std::uint64_t>(
            std::ceil(p * static_cast<double>(total))) - 1;
        std::uint64_t cumulative = 0;
        for (std::size_t bucket = 0; bucket < chunk_histogram_.size(); ++bucket) {
            cumulative += chunk_histogram_[bucket];
            if (cumulative > rank) {
                return static_cast<std::uint64_t>(bucket) * 1000;
            }
        }
        return chunk_max_ns_;
    };
    result_.chunk_stats.p50_ns = value_at(0.50);
    result_.chunk_stats.p99_ns = value_at(0.99);
    result_.chunk_stats.max_ns = chunk_max_ns_;
}

SessionResult analyze_whole_file(std::string_view bytes, const Budgets& budgets) {
    Session session(budgets);
    session.feed(bytes);
    session.finish();
    return std::move(session.result());
}

}  // namespace ink
