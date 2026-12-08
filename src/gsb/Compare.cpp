#include "gsb/Compare.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <sstream>

namespace gsb {

namespace {

void addDifference(FrameComparison& comparison, std::vector<std::string>& differences,
                    const std::string& message) {
    comparison.matched = false;
    comparison.differences.push_back(message);
    differences.push_back(message);
}

std::string previewIndices(const std::vector<std::uint32_t>& indices, std::size_t limit = 6) {
    std::ostringstream out;
    const std::size_t count = std::min(indices.size(), limit);
    for (std::size_t i = 0; i < count; ++i) {
        if (i) out << ',';
        out << indices[i];
    }
    if (indices.size() > limit) out << ",...(" << indices.size() << ')';
    return out.str();
}

}  // namespace

JsonValue ComparisonReport::toJson() const {
    JsonValue root = JsonValue::object();
    root["pass"] = pass;
    root["truth_frame_count"] = truth_frame_count;
    root["account_frame_count"] = account_frame_count;
    root["truth_recoverable_count"] = truth_recoverable_count;
    root["account_recoverable_count"] = account_recoverable_count;
    root["field_mismatch_frames"] = field_mismatch_frames;
    root["offset_mismatch_frames"] = offset_mismatch_frames;
    root["flag_mismatch_count"] = flag_mismatch_count;
    root["header_field_mismatch_count"] = header_field_mismatch_count;
    root["index_mismatch_frames"] = index_mismatch_frames;
    root["context_mismatch_frames"] = context_mismatch_frames;
    root["extension_mismatch_frames"] = extension_mismatch_frames;
    root["content_hash_mismatch_frames"] = content_hash_mismatch_frames;
    root["bit_offset_wrong_count"] = bit_offset_wrong_count;
    root["bit_fault_missing_count"] = bit_fault_missing_count;
    root["bit_fault_extra_count"] = bit_fault_extra_count;
    root["reexport_false_positive_count"] = reexport_false_positive_count;
    root["reexport_false_negative_count"] = reexport_false_negative_count;
    root["boundary_mismatch_count"] = boundary_mismatch_count;
    root["boundary_missing_count"] = boundary_missing_count;
    root["boundary_extra_count"] = boundary_extra_count;
    root["good_frame_false_unavailable_count"] = good_frame_false_unavailable_count;
    root["recovered_ratio"] = recovered_ratio;
    root["good_frame_false_rate"] = good_frame_false_rate;
    root["allowed_good_false_count"] = allowed_good_false_count;

    JsonValue frames = JsonValue::array();
    for (const FrameComparison& comparison : frame_comparisons) {
        JsonValue frame = JsonValue::object();
        frame["sequence"] = comparison.sequence;
        frame["matched"] = comparison.matched;
        JsonValue differences = JsonValue::array();
        for (const std::string& difference : comparison.differences) differences.push(JsonValue(difference));
        frame["differences"] = std::move(differences);
        frames.push(std::move(frame));
    }
    root["frame_comparisons"] = std::move(frames);
    return root;
}

std::string ComparisonReport::summaryLine() const {
    char buffer[1024];
    std::snprintf(buffer, sizeof(buffer),
                  "frames=%u/%u field_mismatch=%u offset_mismatch=%u flag_mismatch=%u "
                  "header_mismatch=%u index_mismatch=%u context_mismatch=%u ext_mismatch=%u "
                  "hash_mismatch=%u "
                  "bit_offset_wrong=%u bit_missing=%u bit_extra=%u reexport_fp=%u reexport_fn=%u "
                  "boundary_mismatch=%u boundary_missing=%u boundary_extra=%u "
                  "good_false_unavailable=%u/%u recovered_ratio=%.4f pass=%s",
                  truth_frame_count, account_frame_count, field_mismatch_frames, offset_mismatch_frames,
                  flag_mismatch_count, header_field_mismatch_count, index_mismatch_frames,
                  context_mismatch_frames, extension_mismatch_frames, content_hash_mismatch_frames,
                  bit_offset_wrong_count,
                  bit_fault_missing_count, bit_fault_extra_count, reexport_false_positive_count,
                  reexport_false_negative_count, boundary_mismatch_count, boundary_missing_count,
                  boundary_extra_count, good_frame_false_unavailable_count, allowed_good_false_count,
                  recovered_ratio, pass ? "true" : "false");
    return std::string(buffer);
}

ComparisonReport compareManifests(const TruthManifest& truth,
                                  const std::vector<FrameAccount>& accounts,
                                  const DecodeSummary* summary) {
    ComparisonReport report;
    report.truth_frame_count = truth.frame_count;
    report.account_frame_count = static_cast<std::uint32_t>(accounts.size());
    report.allowed_good_false_count = static_cast<std::uint32_t>(std::floor(0.02 * truth.frame_count + 1e-9));

    std::map<std::uint32_t, const FrameAccount*> accountBySequence;
    for (const FrameAccount& account : accounts) accountBySequence[account.sequence] = &account;

    for (const FrameAccount& truthFrame : truth.frames) {
        FrameComparison comparison;
        comparison.sequence = truthFrame.sequence;
        std::vector<std::string> differences;

        const auto found = accountBySequence.find(truthFrame.sequence);
        if (found == accountBySequence.end()) {
            addDifference(comparison, differences, "missing account frame");
            report.offset_mismatch_frames++;
            report.field_mismatch_frames++;
            report.frame_comparisons.push_back(comparison);
            continue;
        }
        const FrameAccount& actual = *found->second;

        if (truthFrame.start_offset != actual.start_offset ||
            truthFrame.end_offset_exclusive != actual.end_offset_exclusive) {
            addDifference(comparison, differences,
                           "byte offsets expected [" + std::to_string(truthFrame.start_offset) + "," +
                           std::to_string(truthFrame.end_offset_exclusive) + ") actual [" +
                           std::to_string(actual.start_offset) + "," +
                           std::to_string(actual.end_offset_exclusive) + ")");
            report.offset_mismatch_frames++;
        }

        if (truthFrame.recoverable) ++report.truth_recoverable_count;
        if (actual.recoverable) ++report.account_recoverable_count;
        if (truthFrame.recoverable && !actual.recoverable) {
            ++report.good_frame_false_unavailable_count;
            addDifference(comparison, differences, "recoverable truth frame marked unavailable");
        }
        if (truthFrame.needs_reexport != actual.needs_reexport) {
            if (truthFrame.needs_reexport && !actual.needs_reexport) {
                ++report.reexport_false_negative_count;
                addDifference(comparison, differences, "reexport frame missed");
            } else {
                ++report.reexport_false_positive_count;
                addDifference(comparison, differences, "recoverable frame falsely marked reexport");
            }
        }

        if (truthFrame.recoverable) {
            const OrganizationFields& expectedOrg = truthFrame.organization;
            const OrganizationFields& actualOrg = actual.organization;
            const auto checkU32 = [&](const std::string& name, std::uint32_t expected,
                                     std::uint32_t actualValue) {
                if (expected != actualValue) {
                    ++report.header_field_mismatch_count;
                    addDifference(comparison, differences,
                                  name + " expected " + std::to_string(expected) +
                                  " actual " + std::to_string(actualValue));
                }
            };
            checkU32("warp_count", expectedOrg.warp_count, actualOrg.warp_count);
            checkU32("weft_count", expectedOrg.weft_count, actualOrg.weft_count);
            checkU32("tie_up_count", expectedOrg.tie_up_count, actualOrg.tie_up_count);
            checkU32("draft_width", expectedOrg.draft_width, actualOrg.draft_width);
            checkU32("draft_height", expectedOrg.draft_height, actualOrg.draft_height);
            checkU32("draft_style", expectedOrg.draft_style, actualOrg.draft_style);
            checkU32("index_width_bits", expectedOrg.index_width_bits, actualOrg.index_width_bits);
            checkU32("matrix_width", expectedOrg.matrix_width, actualOrg.matrix_width);
            checkU32("matrix_height", expectedOrg.matrix_height, actualOrg.matrix_height);
            if (expectedOrg.matrix_sha256 != actualOrg.matrix_sha256) {
                ++report.header_field_mismatch_count;
                addDifference(comparison, differences, "organization matrix hash mismatch");
            }

            const auto checkFlag = [&](const std::string& name, bool expected, bool actualValue) {
                if (expected != actualValue) {
                    ++report.flag_mismatch_count;
                    addDifference(comparison, differences,
                                  "flag " + name + " expected " + (expected ? "1" : "0") +
                                  " actual " + (actualValue ? "1" : "0"));
                }
            };
            checkFlag("warp_face", truthFrame.flags.warp_face, actual.flags.warp_face);
            checkFlag("weft_face", truthFrame.flags.weft_face, actual.flags.weft_face);
            checkFlag("reinforced_edge", truthFrame.flags.reinforced_edge, actual.flags.reinforced_edge);
            checkFlag("has_tie_up", truthFrame.flags.has_tie_up, actual.flags.has_tie_up);
            checkFlag("has_extension", truthFrame.flags.has_extension, actual.flags.has_extension);
            checkFlag("local_index_override", truthFrame.flags.local_index_override,
                      actual.flags.local_index_override);
            if (truthFrame.flags.padding_bits != actual.flags.padding_bits) {
                ++report.flag_mismatch_count;
                addDifference(comparison, differences, "flag padding bits mismatch");
            }

            if (truthFrame.index_count != actual.index_count || truthFrame.indices != actual.indices) {
                ++report.index_mismatch_frames;
                addDifference(comparison, differences, "palette index sequence mismatch");
            }
            if (truthFrame.indices_sha256 != actual.indices_sha256) {
                ++report.index_mismatch_frames;
                addDifference(comparison, differences, "palette index hash mismatch");
            }
            if (truthFrame.resolved_colors != actual.resolved_colors ||
                truthFrame.resolved_sha256 != actual.resolved_sha256) {
                ++report.index_mismatch_frames;
                addDifference(comparison, differences, "resolved palette colors/context mismatch");
            }

            if (truthFrame.context_mode != actual.context_mode ||
                truthFrame.context_source != actual.context_source ||
                truthFrame.context_id != actual.context_id) {
                ++report.context_mismatch_frames;
                addDifference(comparison, differences,
                              "index context expected " + truthFrame.context_source + "(" +
                              truthFrame.context_id + ") actual " + actual.context_source + "(" +
                              actual.context_id + ")");
            }

            const ExtensionInfo& expectedExt = truthFrame.extension;
            const ExtensionInfo& actualExt = actual.extension;
            if (expectedExt.present != actualExt.present || expectedExt.tag != actualExt.tag ||
                expectedExt.type != actualExt.type ||
                expectedExt.declared_length != actualExt.declared_length ||
                expectedExt.actual_length != actualExt.actual_length ||
                expectedExt.length_mismatch != actualExt.length_mismatch ||
                expectedExt.payload_sha256 != actualExt.payload_sha256) {
                ++report.extension_mismatch_frames;
                addDifference(comparison, differences, "extension block accounting mismatch");
            }

            if (!truthFrame.content_hash.empty() && !actual.content_hash.empty() &&
                truthFrame.content_hash != actual.content_hash) {
                ++report.content_hash_mismatch_frames;
                addDifference(comparison, differences, "frame content hash mismatch");
            }

            for (std::size_t faultIndex = 0; faultIndex < truthFrame.bit_errors.size(); ++faultIndex) {
                const BitFaultRecord& expectedFault = truthFrame.bit_errors[faultIndex];
                if (faultIndex >= actual.bit_errors.size()) {
                    ++report.bit_fault_missing_count;
                    addDifference(comparison, differences,
                                   "missing bit fault at " + expectedFault.segment_id + ":" +
                                   std::to_string(expectedFault.bit_offset));
                    continue;
                }
                const BitFaultRecord& actualFault = actual.bit_errors[faultIndex];
                if (expectedFault.category != actualFault.category ||
                    expectedFault.segment_id != actualFault.segment_id ||
                    expectedFault.bit_offset != actualFault.bit_offset) {
                    ++report.bit_offset_wrong_count;
                    addDifference(comparison, differences,
                                   "bit offset mismatch expected " + expectedFault.category + "/" +
                                   expectedFault.segment_id + "#" + std::to_string(expectedFault.bit_offset) +
                                   " actual " + actualFault.category + "/" + actualFault.segment_id + "#" +
                                   std::to_string(actualFault.bit_offset));
                }
            }
            if (actual.bit_errors.size() > truthFrame.bit_errors.size()) {
                report.bit_fault_extra_count +=
                    static_cast<std::uint32_t>(actual.bit_errors.size() - truthFrame.bit_errors.size());
                addDifference(comparison, differences, "unexpected extra bit fault records");
            }
        }

        if (!differences.empty()) ++report.field_mismatch_frames;
        report.frame_comparisons.push_back(comparison);
    }

    for (const FrameAccount& account : accounts) {
        if (accountBySequence.find(account.sequence) == accountBySequence.end() ||
            std::none_of(truth.frames.begin(), truth.frames.end(),
                         [&](const FrameAccount& frame) { return frame.sequence == account.sequence; })) {
            FrameComparison comparison;
            comparison.sequence = account.sequence;
            addDifference(comparison, comparison.differences, "account frame absent from truth");
            report.frame_comparisons.push_back(comparison);
            report.field_mismatch_frames++;
        }
    }

    if (summary != nullptr) {
        for (const DamageSegmentTruth& segment : truth.damage_segments) {
            const ResyncEvent* event = nullptr;
            if (segment.index < summary->resync_events.size() &&
                summary->resync_events[segment.index].segment_index == segment.index) {
                event = &summary->resync_events[segment.index];
            } else {
                for (const ResyncEvent& candidate : summary->resync_events) {
                    if (candidate.segment_index == segment.index) {
                        event = &candidate;
                        break;
                    }
                }
            }
            if (!segment.has_expected_boundary) continue;
            if (event == nullptr) {
                ++report.boundary_missing_count;
            } else if (event->boundary_offset != segment.expected_boundary_offset) {
                ++report.boundary_mismatch_count;
            }
        }
        if (summary->resync_events.size() > truth.damage_segments.size()) {
            report.boundary_extra_count =
                static_cast<std::uint32_t>(summary->resync_events.size() - truth.damage_segments.size());
        }
    }

    report.recovered_ratio = report.truth_recoverable_count == 0
                                 ? 1.0
                                 : static_cast<double>(report.account_recoverable_count) /
                                       static_cast<double>(report.truth_recoverable_count);
    report.good_frame_false_rate =
        truth.frame_count == 0 ? 0.0
                              : static_cast<double>(report.good_frame_false_unavailable_count) /
                                    static_cast<double>(truth.frame_count);

    report.pass = report.account_frame_count == report.truth_frame_count &&
                  report.field_mismatch_frames == 0 && report.offset_mismatch_frames == 0 &&
                  report.flag_mismatch_count == 0 && report.header_field_mismatch_count == 0 &&
                  report.index_mismatch_frames == 0 && report.context_mismatch_frames == 0 &&
                  report.extension_mismatch_frames == 0 &&
                  report.content_hash_mismatch_frames == 0 &&
                  report.bit_offset_wrong_count == 0 &&
                  report.bit_fault_missing_count == 0 && report.bit_fault_extra_count == 0 &&
                  report.reexport_false_positive_count == 0 &&
                  report.reexport_false_negative_count == 0 &&
                  report.boundary_mismatch_count == 0 && report.boundary_missing_count == 0 &&
                  report.boundary_extra_count == 0 &&
                  report.good_frame_false_unavailable_count <= report.allowed_good_false_count &&
                  report.recovered_ratio >= 0.95;
    return report;
}

std::string buildComparisonText(const TruthManifest& truth,
                                const std::vector<FrameAccount>& accounts,
                                const ComparisonReport& report) {
    std::map<std::uint32_t, const FrameAccount*> bySequence;
    for (const FrameAccount& account : accounts) bySequence[account.sequence] = &account;

    std::ostringstream out;
    out << "GSB frame-by-frame truth comparison\n";
    out << "seed=" << truth.seed << " profile=" << truth.profile
        << " frames=" << truth.frame_count << " pass=" << (report.pass ? "YES" : "NO") << "\n";
    out << report.summaryLine() << "\n\n";
    out << "seq fid | byte range | org (warp,weft,tie,dx,dy,style,w) matrix | flags | context | "
           "indices[preview] | faults | resync | verdict\n";

    for (const FrameAccount& expected : truth.frames) {
        const FrameAccount* actual = bySequence.count(expected.sequence) ? bySequence.at(expected.sequence) : nullptr;
        out << expected.sequence << ' ' << expected.frame_id << " | ";
        out << expected.start_offset << '-' << expected.end_offset_exclusive << " | ";
        const OrganizationFields& org = expected.organization;
        out << '(' << org.warp_count << ',' << org.weft_count << ',' << org.tie_up_count << ','
            << org.draft_width << ',' << org.draft_height << ',' << org.draft_style << ','
            << org.index_width_bits << ") " << org.matrix_width << 'x' << org.matrix_height << " | ";
        const FlagSet& flags = expected.flags;
        out << static_cast<int>(flags.warp_face) << static_cast<int>(flags.weft_face)
            << static_cast<int>(flags.reinforced_edge) << static_cast<int>(flags.has_tie_up)
            << static_cast<int>(flags.has_extension) << static_cast<int>(flags.local_index_override)
            << " pad=" << static_cast<unsigned>(flags.padding_bits) << " | ";
        out << expected.context_source << ':' << expected.context_id << " | ";
        out << expected.index_count << "[" << previewIndices(expected.indices) << "] | ";
        if (expected.bit_errors.empty()) {
            out << "-";
        } else {
            for (std::size_t i = 0; i < expected.bit_errors.size(); ++i) {
                if (i) out << ';';
                const BitFaultRecord& fault = expected.bit_errors[i];
                out << fault.category << '/' << fault.segment_id << "#" << fault.bit_offset;
            }
        }
        out << " | ";
        if (actual != nullptr) out << actual->resync_start_byte;
        else out << "MISSING";
        out << " | ";
        if (!expected.recoverable) {
            out << "REEXPORT";
        } else if (actual != nullptr && actual->recoverable) {
            out << "DIRECT_OK:" << actual->status;
        } else {
            out << "DECODER_UNAVAILABLE";
        }
        if (expected.recoverable && actual != nullptr && actual->content_hash != expected.content_hash &&
            !expected.content_hash.empty() && !actual->content_hash.empty()) {
            out << " HASH_DIFF";
        }
        out << '\n';

        const auto comparison = std::find_if(report.frame_comparisons.begin(),
                                              report.frame_comparisons.end(),
                                              [&](const FrameComparison& item) {
                                                  return item.sequence == expected.sequence;
                                              });
        if (comparison != report.frame_comparisons.end() && !comparison->matched) {
            for (const std::string& difference : comparison->differences) {
                out << "    DIFF: " << difference << '\n';
            }
        }
    }
    return out.str();
}

}  // namespace gsb
