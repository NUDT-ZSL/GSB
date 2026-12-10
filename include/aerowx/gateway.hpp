#pragma once

#include "aerowx/model.hpp"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

namespace aerowx {

struct GatewayOptions {
    bool capture_raw_body = true;
    bool capture_decoded_offsets = false;
    bool recover_at_header_line = true;
    std::size_t reorder_capacity_bytes = 24U * 1024U * 1024U;
};

class Gateway {
public:
    Gateway(GatewayOptions options, RecordSink* sink);
    ~Gateway();

    Gateway(const Gateway&) = delete;
    Gateway& operator=(const Gateway&) = delete;

    // Receives a span identified by its original wire offset. Sequential feeds
    // take the zero-copy path; gaps are queued until the contiguous prefix can
    // be released to the parser.
    bool receive(std::uint64_t wire_offset, const std::uint8_t* data,
                 std::size_t size, std::string* error = nullptr);

    // Convenience path for input already known to be in wire order.
    void receive_in_order(const std::uint8_t* data, std::size_t size);
    void receive_byte_in_order(std::uint8_t value);
    void receive_byte_run_in_order(const std::uint8_t* data, std::size_t size);

    void finish();

    const RunStats& stats() const;
    PendingView pending() const;
    std::uint64_t next_expected_offset() const;
    bool failed() const;
    std::string failure_reason() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace aerowx
