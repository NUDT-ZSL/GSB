#ifndef GS_IO_HPP
#define GS_IO_HPP

#include "kernel.hpp"

#include <string>
#include <vector>

namespace gsk {

std::vector<Entry> read_entries_file(const std::string& path);
QueryBatch read_queries_file(const std::string& path);

} // namespace gsk

#endif
