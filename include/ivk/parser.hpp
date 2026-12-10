#pragma once

#include "ivk/model.hpp"

#include <string>
#include <vector>

namespace ivk {

std::vector<SampleRecord> parse_samples_file(const std::string& path);
std::vector<IntervalDeclaration> parse_intervals_file(const std::string& path);

std::vector<SampleRecord> parse_samples_text(const std::string& text,
                                             const std::string& source_name);
std::vector<IntervalDeclaration> parse_intervals_text(
    const std::string& text, const std::string& source_name);

std::vector<ViewSpec> make_depth_views(const std::vector<std::int64_t>& thresholds);

}  // namespace ivk
