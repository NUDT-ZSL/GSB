#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace gsb {

struct ProfileSpec {
    std::string name;
    std::uint64_t salt = 0;
    std::uint32_t frame_count = 16;
    std::uint32_t matrix_width = 64;
    std::uint32_t matrix_height = 64;
    bool variable_matrix = false;
    std::uint32_t cell_count_base = 32;
    std::uint32_t cell_count_spread = 128;
    bool empty_first_frame = false;
    bool include_valid_extensions = false;
    std::uint32_t extension_mismatch_count = 0;
    std::uint32_t bit_fault_count = 0;
    std::vector<std::vector<std::uint32_t>> damage_groups;
};

ProfileSpec profileDemo();
ProfileSpec profileEmptyFrame();
ProfileSpec profileSingleFrame();
ProfileSpec profileBaseline();
ProfileSpec profileAlignment();
ProfileSpec profileBitFaults();
ProfileSpec profileIndexContext();
ProfileSpec profileResync();
ProfileSpec profilePerformanceClean();
ProfileSpec profilePerformanceMalformed();
ProfileSpec profilePressure50();
ProfileSpec profileByName(const std::string& name);
std::vector<ProfileSpec> validationProfiles();

void generateProfile(const ProfileSpec& spec, const std::string& outputDirectory, std::uint64_t seed);
void generateSuite(const std::string& rootDirectory, std::uint64_t seed);

}  // namespace gsb
