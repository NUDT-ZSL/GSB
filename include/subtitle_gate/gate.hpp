#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <iosfwd>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace subtitle_gate {

inline constexpr char kMagic[8] = {'G', 'S', 'B', 'S', 'U', 'B', '0', '1'};
inline constexpr uint8_t kVersion = 1;
inline constexpr size_t kHeaderSize = 18;

enum FrameType : uint8_t {
    kEventStart = 1,
    kTextFragment = 2,
    kCancelEvent = 3,
};

enum LanguageId : uint8_t {
    kLanguageUnknown = 0,
    kLanguageZh = 1,
    kLanguageEn = 2,
};

struct Utf8Result {
    bool ok = false;
    bool incomplete = false;
    size_t error_offset = 0;
    std::string text;
};

Utf8Result decode_utf8_strict(const unsigned char* data, size_t size);
std::string json_escape(const std::string& value);
std::string language_code(uint8_t language_id);

struct GateConfig {
    std::string run_id = "run";
    std::string fixed_timestamp;
    std::ostream* fragments_out = nullptr;
    std::ostream* ledger_out = nullptr;
    std::ostream* seals_out = nullptr;
    std::ostream* requests_out = nullptr;
};

struct GateStats {
    uint64_t bytes_fed = 0;
    uint64_t frames_seen = 0;
    uint64_t fragments = 0;
    uint64_t deliveries = 0;
    uint64_t seals = 0;
    uint64_t requests = 0;
    uint64_t empty_fragments = 0;
    uint64_t canceled_fragments = 0;
    uint64_t unknown_owner_fragments = 0;
    uint64_t decode_failed_fragments = 0;
    uint64_t premature_screen = 0;
    uint64_t replacement_screen = 0;
    uint64_t cross_event_attribution = 0;
};

class Gate {
public:
    explicit Gate(GateConfig config);

    void feed(const unsigned char* data, size_t size);
    void finish();

    const GateStats& stats() const { return stats_; }

private:
    void process_frame(uint64_t frame_start, const unsigned char* frame, size_t frame_size);
    void handle_text(uint64_t frame_start, const unsigned char* header,
                     const unsigned char* payload, size_t payload_size);
    void handle_cancel(uint64_t frame_start, const unsigned char* header);
    void write_fragment(const std::string& line);
    void write_ledger(const std::string& line);
    void write_seal(const std::string& line);
    void write_request(const std::string& line);
    std::string timestamp() const;
    static uint32_t read_u32_be(const unsigned char* p);
    static uint16_t read_u16_be(const unsigned char* p);
    static uint64_t owner_key(uint32_t event_seq, uint8_t language);

    GateConfig config_;
    GateStats stats_;
    std::string buffer_;
    size_t position_ = 0;
    uint64_t buffer_base_offset_ = 0;
    uint64_t ledger_index_ = 0;
    std::unordered_set<uint64_t> started_owners_;
    std::unordered_set<uint32_t> canceled_events_;
    std::unordered_map<uint32_t, uint64_t> delivered_count_by_event_;
    std::unordered_map<uint32_t, uint64_t> last_delivered_end_by_event_;
};

struct ChunkRange {
    size_t offset = 0;
    size_t length = 0;
};

using ChunkEmitter = std::function<void(size_t offset, size_t length)>;
void for_each_chunk(const std::string& data, const std::string& mode, uint64_t fixed_size,
                    const std::string& chunk_sizes, const ChunkEmitter& emit);
std::vector<ChunkRange> make_chunks(const std::string& data, const std::string& mode,
                                    uint64_t fixed_size, const std::string& chunk_sizes);

}  // namespace subtitle_gate
