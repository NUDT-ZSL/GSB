#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "brm/model.hpp"

namespace brm {

class StreamMerger {
public:
    explicit StreamMerger(ParserOptions options = {}, RecordSink sink = {});
    ~StreamMerger();

    StreamMerger(const StreamMerger&) = delete;
    StreamMerger& operator=(const StreamMerger&) = delete;

    void feed(const std::uint8_t* data, std::size_t size);
    void feed(std::string_view data);
    void finish();

    std::vector<PendingFragment> pendingFragments();
    const ParseMetrics& metrics() const;
    void setSink(RecordSink sink);

private:
    struct Frame;
    struct ActiveRecord;
    struct ActiveDescription;

    enum class LexState {
        Text,
        Markup,
        Comment,
        CData,
        CDataLookahead,
        ProcessingInstruction
    };

    void processBytes(const std::uint8_t* data, std::size_t size,
                      std::uint64_t base_offset);
    void consumeByte(std::uint8_t value, std::uint64_t offset);
    void routeTextByte(std::uint8_t value, std::uint64_t offset);
    void flushPlainSegment();
    void beginMarkup(std::uint8_t value, std::uint64_t offset);
    void handleMarkupByte(std::uint8_t value, std::uint64_t offset);
    void beginComment(std::uint64_t offset);
    void handleCommentByte(std::uint8_t value, std::uint64_t offset);
    void beginCData(std::uint64_t offset);
    void handleCDataByte(std::uint8_t value, std::uint64_t offset);
    void handleCDataLookaheadByte(std::uint8_t value, std::uint64_t offset);
    void recoverCDataBoundary(const std::string& boundary,
                              std::uint64_t start, std::uint64_t end);
    void beginProcessingInstruction(std::uint64_t offset);
    void handleProcessingInstructionByte(std::uint8_t value,
                                         std::uint64_t offset);
    void parseCompleteTag(std::uint64_t end_offset);
    void handleStartTag(const std::string& tag, const std::string& name,
                        std::size_t name_end, std::uint64_t end_offset);
    void handleEndTag(const std::string& tag, std::uint64_t end_offset);
    void parseAttributes(const std::string& tag, std::size_t name_end,
                         std::vector<Attribute>& attributes,
                         bool& self_closing) const;
    std::string framePath(const Frame& parent, const std::string& name,
                          int occurrence) const;
    bool isRecordName(const std::string& name) const;
    bool isDescriptionName(const std::string& name) const;
    bool isIdAttribute(const std::string& name) const;
    bool isStationAttribute(const std::string& name) const;

    void completeDescription(std::uint64_t end_offset);
    void completeRecord(std::uint64_t end_offset);
    RecordResult buildDescriptionResult(std::uint64_t close_end,
                                        bool incomplete);
    void emitResult(RecordResult result);
    void emitRecordError(const std::string& status, const std::string& verdict,
                         const std::string& code, const std::string& category,
                         const std::string& message, ByteRange range,
                         bool tail_truncated = false);
    void emitTailResult();
    void addDiagnostic(RecordResult& result, const std::string& code,
                       const std::string& category, const std::string& severity,
                       const std::string& message, ByteRange range) const;
    void collectResolvedPending(RecordResult& result) const;
    std::vector<PendingFragment> buildPendingFragments() const;
    void rememberPending(const std::vector<PendingFragment>& fragments);

    ParserOptions options_;
    RecordSink sink_;
    ParseMetrics metrics_;

    std::uint64_t total_bytes_ = 0;
    std::uint64_t records_started_ = 0;
    bool finished_ = false;

    LexState lex_state_ = LexState::Text;
    std::string markup_buffer_;
    std::uint64_t markup_start_ = 0;
    char markup_quote_ = 0;

    std::string special_buffer_;
    std::uint64_t special_start_ = 0;
    std::uint64_t special_content_start_ = 0;

    std::string lookahead_buffer_;
    std::uint64_t lookahead_start_ = 0;

    std::vector<Frame> stack_;
    std::unique_ptr<ActiveRecord> record_;
    std::unique_ptr<ActiveDescription> description_;

    std::unordered_map<std::uint64_t, std::vector<std::string>> issued_pending_;
    std::unordered_set<std::string> issued_pending_ids_;
};

} // namespace brm
