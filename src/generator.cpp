#include "generator.hpp"

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace gsb::network {

namespace {

struct Profile {
    std::uint64_t points = 50000;
    std::uint64_t edges = 500000;
    std::uint32_t bands = 3;
    std::uint64_t dense_neighbors = 20000;
    std::uint64_t chain_start = 26000;
    std::uint64_t chain_vertices = 5000;
    std::uint64_t mesh_start = 38000;
    std::uint64_t mesh_width = 100;
    std::uint64_t mesh2_start = 39000;
    std::uint64_t mesh2_width = 500;
};

Profile profile_for(const std::string& name) {
    if (name == "base" || name == "1x") {
        return Profile{};
    }
    if (name == "3x" || name == "scale3") {
        Profile profile;
        profile.points = 150000;
        profile.edges = 1500000;
        profile.bands = 9;
        profile.dense_neighbors = 60000;
        profile.chain_start = 80000;
        profile.chain_vertices = 30000;
        profile.mesh_start = 115000;
        profile.mesh_width = 200;
        profile.mesh2_start = 120000;
        profile.mesh2_width = 1200;
        return profile;
    }
    if (name == "mixed" || name == "stress") {
        Profile profile;
        profile.points = 60000;
        profile.edges = 600000;
        profile.bands = 3;
        profile.dense_neighbors = 30000;
        profile.chain_start = 35000;
        profile.chain_vertices = 12000;
        profile.mesh_start = 48000;
        profile.mesh_width = 220;
        profile.mesh2_start = 51000;
        profile.mesh2_width = 700;
        return profile;
    }
    if (name == "tiny") {
        Profile profile;
        profile.points = 96;
        profile.edges = 480;
        profile.bands = 3;
        profile.dense_neighbors = 24;
        profile.chain_start = 25;
        profile.chain_vertices = 10;
        profile.mesh_start = 34;
        profile.mesh_width = 4;
        profile.mesh2_start = 38;
        profile.mesh2_width = 5;
        return profile;
    }
    throw std::invalid_argument("unknown corpus profile: " + name);
}

std::uint64_t mix64(std::uint64_t value) {
    value += 0x9E3779B97F4A7C15ULL;
    value = (value ^ (value >> 30U)) * 0xBF58476D1CE4E5B9ULL;
    value = (value ^ (value >> 27U)) * 0x94D049BB133111EBULL;
    return value ^ (value >> 31U);
}

std::string point_id(std::uint64_t index) {
    std::ostringstream out;
    out << 'P' << std::setw(8) << std::setfill('0') << index;
    return out.str();
}

std::int64_t coordinate_for(std::uint64_t index, std::uint64_t seed) {
    const std::uint64_t value = mix64(index * 0xD1342543DE82EF95ULL + seed);
    return static_cast<std::int64_t>(value % 2000001ULL) - 1000000;
}

std::int64_t noise_for(std::uint64_t index, std::uint64_t seed) {
    const std::uint64_t value = mix64(index * 0x9E3779B97F4A7C15ULL + seed);
    return static_cast<std::int64_t>(value % 11ULL) - 5;
}

struct Reserved {
    std::uint64_t chain_begin = 0;
    std::uint64_t chain_end = 0;
    std::uint64_t isolated_begin = 0;
    std::uint64_t isolated_end = 0;
    std::uint64_t self_loop_begin = 0;
    std::uint64_t self_loop_end = 0;
    std::uint64_t all_void_begin = 0;
    std::uint64_t all_void_end = 0;
    std::uint64_t outlier_begin = 0;
    std::uint64_t invalid_begin = 0;
    std::uint64_t normal_end = 0;
};

Reserved reserved_for(const Profile& profile) {
    Reserved reserved;
    reserved.chain_begin = profile.chain_start;
    reserved.chain_end = profile.chain_start + profile.chain_vertices;
    reserved.invalid_begin = profile.points - 5;
    reserved.outlier_begin = reserved.invalid_begin - 4;
    reserved.all_void_end = reserved.outlier_begin;
    reserved.all_void_begin = reserved.all_void_end - 12;
    reserved.self_loop_end = reserved.all_void_begin;
    reserved.self_loop_begin = reserved.self_loop_end - 12;
    reserved.isolated_end = reserved.self_loop_begin;
    reserved.isolated_begin = reserved.isolated_end - 20;
    reserved.normal_end = reserved.isolated_begin;
    return reserved;
}

bool in_range(std::uint64_t value, std::uint64_t begin, std::uint64_t end) {
    return value >= begin && value < end;
}

std::uint64_t sanitize_vertex(std::uint64_t value, const Reserved& reserved) {
    if (in_range(value, reserved.chain_begin, reserved.chain_end)) {
        value = (value + (reserved.chain_end - reserved.chain_begin)) %
                reserved.normal_end;
    }
    if (value >= reserved.normal_end) {
        return value % reserved.normal_end;
    }
    return value;
}

void write_edge(std::ofstream& out, std::uint64_t from, std::uint64_t to,
                std::uint32_t band, std::int64_t observation, double weight,
                bool voided) {
    out << point_id(from) << '\t' << point_id(to) << '\t' << band << '\t'
        << observation << '\t' << weight << '\t' << (voided ? 1 : 0) << '\n';
}

}  // namespace

GenerateSummary generate_corpus(const GenerateOptions& options) {
    const Profile profile = profile_for(options.profile);
    const Reserved reserved = reserved_for(profile);
    std::filesystem::create_directories(options.output_directory);

    std::vector<std::int64_t> coordinates(profile.points);
    for (std::uint64_t index = 0; index < profile.points; ++index) {
        coordinates[index] = coordinate_for(index, options.seed);
    }

    {
        std::ofstream points(options.output_directory / "points.tsv",
                             std::ios::binary);
        points << "点号\t近似坐标整数缩比值\t点类型\t有效标志\n";
        for (std::uint64_t index = 0; index < profile.points; ++index) {
            const char* type = (index % 17 == 0) ? "检查点" : "控制点";
            const bool valid = !in_range(index, reserved.invalid_begin,
                                         profile.points);
            points << point_id(index) << '\t' << coordinates[index] << '\t'
                   << type << '\t' << (valid ? 1 : 0) << '\n';
        }
    }

    GenerateSummary summary;
    summary.points = profile.points;
    summary.bands = profile.bands;
    summary.dense_row_neighbors = profile.dense_neighbors;
    summary.long_chain_vertices = profile.chain_vertices;
    summary.isolated_points = reserved.isolated_end - reserved.isolated_begin;

    std::ofstream edges(options.output_directory / "edges.tsv",
                        std::ios::binary);
    edges << "起点点号\t终点点号\t波段标识\t观测向量整数量化值\t边权\t作废标记\n";

    const std::uint64_t chain_edges = profile.chain_vertices - 1;
    const std::uint64_t mesh_edges =
        profile.mesh_width * (profile.mesh_width - 1) / 2;
    std::uint64_t regular = profile.edges;
    if (regular < profile.dense_neighbors + chain_edges + mesh_edges) {
        regular = profile.dense_neighbors + chain_edges + mesh_edges;
    }

    for (std::uint64_t index = 0; index < regular; ++index) {
        std::uint64_t from = 0;
        std::uint64_t to = 0;
        bool random_edge = false;
        if (index < profile.dense_neighbors) {
            from = 0;
            to = 1 + index;
        } else if (index < profile.dense_neighbors + chain_edges) {
            const std::uint64_t offset = index - profile.dense_neighbors;
            from = profile.chain_start + offset;
            to = from + 1;
        } else if (index < profile.dense_neighbors + chain_edges + mesh_edges) {
            const std::uint64_t offset =
                index - profile.dense_neighbors - chain_edges;
            std::uint64_t cursor = 0;
            from = profile.mesh_start;
            for (std::uint64_t row = 0; row < profile.mesh_width; ++row) {
                const std::uint64_t per_row = profile.mesh_width - row - 1;
                if (offset < cursor + per_row) {
                    from = profile.mesh_start + row;
                    to = from + 1 + (offset - cursor);
                    break;
                }
                cursor += per_row;
            }
        } else {
            const std::uint64_t hash = mix64(index * 0xA24BAED4963EE407ULL +
                                             options.seed);
            if (index % 5 == 0) {
                from = profile.mesh2_start +
                       (hash % profile.mesh2_width);
                to = profile.mesh2_start +
                     (mix64(hash) % profile.mesh2_width);
            } else {
                random_edge = true;
                from = hash % reserved.normal_end;
                to = (hash >> 32U) % reserved.normal_end;
            }
            if (from == to) {
                to = (to + 1) % reserved.normal_end;
            }
        }
        if (random_edge) {
            from = sanitize_vertex(from, reserved);
            to = sanitize_vertex(to, reserved);
        }
        if (from == to) {
            to = (to + 1) % reserved.normal_end;
        }
        const std::uint32_t band =
            static_cast<std::uint32_t>(index % profile.bands);
        const std::int64_t observation =
            coordinates[to] - coordinates[from] +
            noise_for(index, options.seed);
        const double weight = static_cast<double>(1 + (index % 7));
        const bool voided =
            (index >= 9000 && index < 10000);
        if (voided) {
            ++summary.voided_records;
        }
        write_edge(edges, from, to, band, observation, weight, voided);
        ++summary.edges;

        if (index % 997 == 0) {
            write_edge(edges, from, to, band, observation, weight, voided);
            ++summary.edges;
            ++summary.duplicate_records;
        }
        if (index % 1499 == 0) {
            write_edge(edges, to, from, band, -observation, weight, voided);
            ++summary.edges;
            ++summary.duplicate_records;
        }
        if (index % 1571 == 0) {
            write_edge(edges, from, from, band, 0, weight, false);
            ++summary.edges;
            ++summary.self_loop_records;
        }
    }

    for (std::uint64_t point = reserved.self_loop_begin;
         point < reserved.self_loop_end; ++point) {
        for (std::uint32_t repeat = 0; repeat < 3; ++repeat) {
            write_edge(edges, point, point,
                       repeat % profile.bands, 0,
                       static_cast<double>(1 + repeat), false);
            ++summary.edges;
            ++summary.self_loop_records;
        }
    }

    for (std::uint64_t point = reserved.all_void_begin;
         point < reserved.all_void_end; ++point) {
        for (std::uint32_t repeat = 0; repeat < 4; ++repeat) {
            const std::uint64_t other =
                (point + 1 + repeat) % reserved.normal_end;
            write_edge(edges, point, other,
                       repeat % profile.bands,
                       coordinates[other] - coordinates[point],
                       static_cast<double>(1 + repeat), true);
            ++summary.edges;
            ++summary.voided_records;
        }
    }

    for (std::uint64_t point = reserved.outlier_begin;
         point < reserved.invalid_begin; ++point) {
        const std::uint64_t other = (point * 37 + 11) % reserved.normal_end;
        write_edge(edges, point, other, 0,
                   coordinates[other] - coordinates[point] + 20000000,
                   1.0, false);
        write_edge(edges, other, point, 1,
                   coordinates[point] - coordinates[other] + 20000000,
                   1.0, false);
        summary.edges += 2;
    }

    for (std::uint64_t point = reserved.invalid_begin; point < profile.points;
         ++point) {
        const std::uint64_t other = point % reserved.normal_end;
        write_edge(edges, point, other, 0,
                   coordinates[other] - coordinates[point], 1.0, false);
        ++summary.edges;
    }

    {
        std::ofstream manifest(options.output_directory / "manifest.json",
                               std::ios::binary);
        manifest << "{\n";
        manifest << "  \"profile\": \"" << options.profile << "\",\n";
        manifest << "  \"seed\": " << options.seed << ",\n";
        manifest << "  \"points\": " << summary.points << ",\n";
        manifest << "  \"edges\": " << summary.edges << ",\n";
        manifest << "  \"bands\": " << summary.bands << ",\n";
        manifest << "  \"dense_row_neighbors\": "
                 << summary.dense_row_neighbors << ",\n";
        manifest << "  \"long_chain_vertices\": "
                 << summary.long_chain_vertices << ",\n";
        manifest << "  \"duplicate_records\": " << summary.duplicate_records
                 << ",\n";
        manifest << "  \"voided_records\": " << summary.voided_records << ",\n";
        manifest << "  \"self_loop_records\": " << summary.self_loop_records
                 << ",\n";
        manifest << "  \"isolated_points\": " << summary.isolated_points
                 << ",\n";
        manifest << "  \"correction_limit\": 1000000\n";
        manifest << "}\n";
    }
    return summary;
}

}  // namespace gsb::network
