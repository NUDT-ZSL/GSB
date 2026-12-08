#pragma once

#include <functional>
#include <string>

#include "gsb/Model.h"

namespace gsb {

using FrameSink = std::function<void(const FrameAccount&)>;

// Streams an archive, independently scans frame synchronization boundaries,
// decodes every recoverable frame, and emits one account per directory
// sequence in frame order. Unrecoverable sequences receive deterministic
// re-export accounts with exact directory byte ranges.
DecodeSummary decodeArchive(const std::string& archivePath,
                            const DecodeOptions& options,
                            const FrameSink& sink);

}  // namespace gsb
