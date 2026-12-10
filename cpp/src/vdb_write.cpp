// OpenVDB writer: dense float blocks (VdbVolume, x fastest) as sparse Tree_float_5_4_3 grids.
//
// The layout mirrors what vdb.cpp reads and OpenVDB 10 writes (file format 224): header, file
// metadata, then per grid a descriptor (name, type, stream offsets) followed by the grid: compression
// flags (active-mask: only active voxels are stored, no ZIP / Blosc), metadata (class, bounding box,
// voxel count...), a ScaleTranslateMap, the topology (root -> 32^3 -> 16^3 internal nodes -> 8^3
// leaf masks) and the leaf buffers in the same depth-first order. Voxels at or below `threshold` are
// left out (background 0), so empty space costs nothing.
#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <map>
#include <random>
#include <stdexcept>
#include <string>

#include "easy3d/vdb.hpp"

namespace easy3d {

namespace {

constexpr uint32_t FILE_VERSION = 224;
constexpr uint32_t COMPRESS_ACTIVE_MASK = 0x2;

struct Out {
    std::vector<uint8_t> b;
    template <typename T>
    void put(const T& v) {
        const auto* p = reinterpret_cast<const uint8_t*>(&v);
        b.insert(b.end(), p, p + sizeof(T));
    }
    void str(const std::string& s) {
        put(static_cast<uint32_t>(s.size()));
        b.insert(b.end(), s.begin(), s.end());
    }
    void bytes(const void* p, size_t n) {
        const auto* q = static_cast<const uint8_t*>(p);
        b.insert(b.end(), q, q + n);
    }
    size_t pos() const { return b.size(); }
    template <typename T>
    void patch(size_t at, const T& v) { std::memcpy(b.data() + at, &v, sizeof(T)); }
};

struct Leaf {
    uint64_t mask[8] = {};
    float values[512] = {};
};

using Key = std::array<int, 3>;

int floor_to(int v, int span) { return static_cast<int>(std::floor(double(v) / span)) * span; }

// io::writeCompressedValues with active-mask compression and a background of 0: a metadata byte,
// then only the active values (inactive ones are all the background).
void write_values(Out& o, const float* values, size_t count, const uint64_t* mask) {
    o.put<int8_t>(0);   // NO_MASK_OR_INACTIVE_VALS
    for (size_t i = 0; i < count; ++i)
        if ((mask[i >> 6] >> (i & 63)) & 1u) o.put(values[i]);
}

void meta_string(Out& o, const std::string& name, const std::string& value) {
    o.str(name);
    o.str("string");
    o.put(static_cast<uint32_t>(value.size()));
    o.bytes(value.data(), value.size());
}

// Returns where the leaf buffers start (the descriptor's block position: OpenVDB seeks there).
size_t write_grid(Out& o, const VdbVolume& v, float threshold) {
    if (v.nx <= 0 || v.ny <= 0 || v.nz <= 0 || v.values.size() < size_t(v.nx) * v.ny * v.nz)
        throw std::invalid_argument("write_vdb: grid '" + v.name + "' has no values");
    const auto& m = v.index_to_world;
    if (std::abs(m[1]) + std::abs(m[2]) + std::abs(m[4]) + std::abs(m[6]) + std::abs(m[8]) + std::abs(m[9]) > 1e-9)
        throw std::invalid_argument("write_vdb: only axis-aligned grids (scale + translation)");
    const int step = std::max(1, v.step);
    // leaves
    std::map<Key, Leaf> leaves;
    std::array<int, 3> lo{INT32_MAX, INT32_MAX, INT32_MAX}, hi{INT32_MIN, INT32_MIN, INT32_MIN};
    int64_t active = 0;
    for (int k = 0; k < v.nz; ++k)
        for (int j = 0; j < v.ny; ++j)
            for (int i = 0; i < v.nx; ++i) {
                const float x = v.values[(size_t(k) * v.ny + j) * v.nx + i];
                if (!(x > threshold)) continue;
                const int c[3] = {v.index_min[0] + i * step, v.index_min[1] + j * step, v.index_min[2] + k * step};
                const Key origin{floor_to(c[0], 8), floor_to(c[1], 8), floor_to(c[2], 8)};
                Leaf& leaf = leaves[origin];
                const int n = ((c[0] - origin[0]) << 6) | ((c[1] - origin[1]) << 3) | (c[2] - origin[2]);
                leaf.values[n] = x;
                leaf.mask[n >> 6] |= uint64_t(1) << (n & 63);
                ++active;
                for (int a = 0; a < 3; ++a) {
                    lo[a] = std::min(lo[a], c[a]);
                    hi[a] = std::max(hi[a], c[a]);
                }
            }
    // internal nodes: 4096-voxel (32^3 of 128) and 128-voxel (16^3 of 8)
    std::map<Key, std::map<Key, std::vector<Key>>> tree;
    for (const auto& [origin, leaf] : leaves) {
        const Key n1{floor_to(origin[0], 128), floor_to(origin[1], 128), floor_to(origin[2], 128)};
        const Key n2{floor_to(origin[0], 4096), floor_to(origin[1], 4096), floor_to(origin[2], 4096)};
        tree[n2][n1].push_back(origin);
    }
    auto index = [](const Key& child, const Key& parent, int child_log2, int log2) {
        const int dx = (child[0] - parent[0]) >> child_log2, dy = (child[1] - parent[1]) >> child_log2;
        const int dz = (child[2] - parent[2]) >> child_log2;
        return uint32_t((dx << (2 * log2)) | (dy << log2) | dz);
    };

    o.put(COMPRESS_ACTIVE_MASK);
    // metadata
    o.put(static_cast<uint32_t>(active > 0 ? 7 : 5));
    meta_string(o, "class", "fog volume");
    meta_string(o, "name", v.name.empty() ? "density" : v.name);   // OpenVDB's grid name lives here
    meta_string(o, "file_compression", "active values");
    o.str("is_saved_as_half_float");
    o.str("bool");
    o.put(uint32_t(1));
    o.put(uint8_t(0));
    meta_string(o, "value_type", "float");
    if (active > 0) {
        o.str("file_bbox_min");
        o.str("vec3i");
        o.put(uint32_t(12));
        for (int a = 0; a < 3; ++a) o.put(static_cast<int32_t>(lo[a]));
        o.str("file_bbox_max");
        o.str("vec3i");
        o.put(uint32_t(12));
        for (int a = 0; a < 3; ++a) o.put(static_cast<int32_t>(hi[a]));
    }
    // transform: index i -> translation + i * scale (voxel centres)
    o.str("ScaleTranslateMap");
    const double s[3] = {m[0], m[5], m[10]}, t[3] = {m[3], m[7], m[11]};
    for (double x : t) o.put(x);
    for (double x : s) o.put(x);
    for (double x : s) o.put(x);                           // voxel size
    for (double x : s) o.put(1.0 / x);                     // inverse scale
    for (double x : s) o.put(1.0 / (x * x));               // inverse scale squared
    for (double x : s) o.put(0.5 / x);                     // inverse twice scale
    // topology
    o.put(int32_t(1));       // buffer count
    o.put(0.0f);             // background
    o.put(uint32_t(0));      // root tiles
    o.put(static_cast<uint32_t>(tree.size()));
    static const float zeros[32768] = {};
    for (const auto& [n2, kids] : tree) {
        for (int a = 0; a < 3; ++a) o.put(static_cast<int32_t>(n2[a]));
        std::vector<uint64_t> child(32768 / 64, 0), none(32768 / 64, 0);
        for (const auto& [n1, ls] : kids) {
            const uint32_t i = index(n1, n2, 7, 5);
            child[i >> 6] |= uint64_t(1) << (i & 63);
        }
        o.bytes(child.data(), child.size() * 8);
        o.bytes(none.data(), none.size() * 8);
        write_values(o, zeros, 32768, none.data());
        for (const auto& [n1, ls] : kids) {   // std::map order = ascending child index
            std::vector<uint64_t> c1(4096 / 64, 0), none1(4096 / 64, 0);
            std::vector<std::pair<uint32_t, Key>> ordered;
            for (const Key& l : ls) ordered.push_back({index(l, n1, 3, 4), l});
            std::sort(ordered.begin(), ordered.end());
            for (const auto& [i, l] : ordered) c1[i >> 6] |= uint64_t(1) << (i & 63);
            o.bytes(c1.data(), c1.size() * 8);
            o.bytes(none1.data(), none1.size() * 8);
            write_values(o, zeros, 4096, none1.data());
            for (const auto& [i, l] : ordered) o.bytes(leaves.at(l).mask, 64);   // leaf topology
        }
    }
    // leaf buffers, same order
    const size_t blocks = o.pos();
    for (const auto& [n2, kids] : tree)
        for (const auto& [n1, ls] : kids) {
            std::vector<std::pair<uint32_t, Key>> ordered;
            for (const Key& l : ls) ordered.push_back({index(l, n1, 3, 4), l});
            std::sort(ordered.begin(), ordered.end());
            for (const auto& [i, l] : ordered) {
                const Leaf& leaf = leaves.at(l);
                o.bytes(leaf.mask, 64);
                write_values(o, leaf.values, 512, leaf.mask);
            }
        }
    return blocks;
}

}  // namespace

void write_vdb(const std::string& path, const std::vector<VdbVolume>& grids, float threshold) {
    if (grids.empty()) throw std::invalid_argument("write_vdb: no grids");
    Out o;
    o.put(int64_t(0x56444220));
    o.put(FILE_VERSION);
    o.put(uint32_t(10));   // library version 10.0
    o.put(uint32_t(0));
    o.put(uint8_t(1));     // grid offsets follow
    std::mt19937_64 rng(std::hash<std::string>{}(path) ^ uint64_t(grids.size()));
    std::string uuid;
    const char* hex = "0123456789abcdef";
    for (int i = 0; i < 36; ++i) uuid += (i == 8 || i == 13 || i == 18 || i == 23) ? '-' : hex[rng() & 15];
    o.bytes(uuid.data(), 36);
    o.put(uint32_t(1));    // file metadata
    meta_string(o, "creator", "Easy3D");
    o.put(static_cast<int32_t>(grids.size()));
    for (const VdbVolume& v : grids) {
        o.str(v.name.empty() ? "density" : v.name);
        o.str("Tree_float_5_4_3");
        o.str("");
        const size_t positions = o.pos();
        o.put(int64_t(0));
        o.put(int64_t(0));
        o.put(int64_t(0));
        const int64_t grid_pos = static_cast<int64_t>(o.pos());
        const size_t blocks = write_grid(o, v, threshold);
        o.patch(positions, grid_pos);
        o.patch(positions + 8, static_cast<int64_t>(blocks));
        o.patch(positions + 16, static_cast<int64_t>(o.pos()));
    }
    std::ofstream f(path, std::ios::binary | std::ios::trunc);
    if (!f) throw std::runtime_error("write_vdb: cannot write " + path);
    f.write(reinterpret_cast<const char*>(o.b.data()), static_cast<std::streamsize>(o.b.size()));
    if (!f) throw std::runtime_error("write_vdb: cannot write " + path);
}

}  // namespace easy3d
