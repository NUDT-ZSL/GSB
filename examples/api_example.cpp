#include "puppet_archive/puppet_archive.hpp"

#include <iostream>
#include <string>

using namespace puppet_archive;

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: puppet_api_example <archive.paf>\n";
        return 2;
    }

    DecodeOptions options;
    options.repro_bytes = 64;
    PuppetDecoder decoder(options);

    ArchiveSummary summary = decoder.decode_file(
        argv[1], [](const MemberResult& member) {
            std::cout << "member=" << member.ordinal
                      << " id=" << member.member_id
                      << " verdict=" << member.verdict
                      << " error=" << member.error_code
                      << " blocks=" << member.blocks.size()
                      << " fields=" << member.fields.size()
                      << " cycles=" << member.cycles.size()
                      << " overlaps=" << member.overlaps.size()
                      << " expansion=" << member.expansion_bytes
                      << '\n';
            for (const CycleInfo& cycle : member.cycles) {
                std::cout << "  cycle block_offset=" << cycle.block_offset
                          << " update_order=" << cycle.update_order
                          << " chain=" << cycle.chain_text << '\n';
            }
            if (member.error != ErrorCode::None) {
                std::cout << "  reason=" << member.reason
                          << " repro=" << member.repro_hex.substr(0, 96) << '\n';
            }
        });

    std::cout << "summary members=" << summary.members_seen
              << " ok=" << summary.ok_count
              << " overlap=" << summary.overlap_count
              << " rejected=" << summary.rejected_count
              << " cycles=" << summary.cycle_count
              << " budget=" << summary.budget_count << '\n';
    if (summary.archive_error.has_value()) {
        const ArchiveError& error = *summary.archive_error;
        std::cout << "archive_error=" << error.error_code << " " << error.reason << '\n';
        return 1;
    }
    return 0;
}
