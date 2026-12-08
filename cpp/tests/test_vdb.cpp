// OpenVDB reader: a hand-written file (tiles, mask compression, Blosc framing, half floats,
// downsampling) everywhere; the sample files from tools/fetch_vfx.py when they are downloaded.
#include <catch_amalgamated.hpp>

#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>

#include "easy3d/vdb.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

struct Out {
    std::vector<uint8_t> b;
    template <typename T>
    void put(T v) {
        const auto* p = reinterpret_cast<const uint8_t*>(&v);
        b.insert(b.end(), p, p + sizeof(T));
    }
    void str(const std::string& s) {
        put<uint32_t>(static_cast<uint32_t>(s.size()));
        b.insert(b.end(), s.begin(), s.end());
    }
    void mask(size_t bits, const std::vector<size_t>& on) {
        std::vector<uint64_t> m(bits / 64, 0);
        for (size_t i : on) m[i >> 6] |= uint64_t(1) << (i & 63);
        for (uint64_t w : m) put(w);
    }
    void bytes(const std::vector<uint8_t>& v) { b.insert(b.end(), v.begin(), v.end()); }
};

uint16_t to_half(float f) {   // exact for the values used here
    uint32_t x;
    std::memcpy(&x, &f, 4);
    const uint32_t s = (x >> 16) & 0x8000u;
    const int e = static_cast<int>((x >> 23) & 0xFF) - 127 + 15;
    if ((x & 0x7FFFFFFF) == 0) return static_cast<uint16_t>(s);
    return static_cast<uint16_t>(s | (static_cast<uint32_t>(e) << 10) | ((x >> 13) & 0x3FF));
}

// Values framed the way io::readData expects with Blosc on: int64 size, then a Blosc block
// (stored, i.e. "memcpyed", so the test does not need a compressor).
void blosc_values(Out& o, const std::vector<uint8_t>& raw, uint8_t typesize) {
    Out blk;
    blk.put<uint8_t>(2);
    blk.put<uint8_t>(1);
    blk.put<uint8_t>(0x02 | 0x01 | (1 << 5));   // memcpyed, shuffle (ignored when stored), LZ4
    blk.put<uint8_t>(typesize);
    blk.put<uint32_t>(static_cast<uint32_t>(raw.size()));
    blk.put<uint32_t>(static_cast<uint32_t>(raw.size()));
    blk.put<uint32_t>(static_cast<uint32_t>(raw.size() + 16));
    blk.bytes(raw);
    o.put<int64_t>(static_cast<int64_t>(blk.b.size()));
    o.bytes(blk.b);
}

std::vector<uint8_t> half_bytes(const std::vector<float>& v) {
    std::vector<uint8_t> r;
    for (float f : v) {
        uint16_t h = to_half(f);
        r.push_back(static_cast<uint8_t>(h & 0xFF));
        r.push_back(static_cast<uint8_t>(h >> 8));
    }
    return r;
}

// One 32^3 internal node at the origin holding one 16^3 node with two leaves, (0,0,0) all
// active with value x / 8 and (8,0,0) with its x = 0 slab active (value 1), plus an active
// 8^3 tile of 0.5 at (0,8,0). Values are half floats, mask compressed, Blosc framed.
std::string write_test_vdb(bool half) {
    auto data = [&](const std::vector<float>& v) {
        if (half) return half_bytes(v);
        std::vector<uint8_t> r(v.size() * 4);
        std::memcpy(r.data(), v.data(), r.size());
        return r;
    };
    const uint8_t ts = half ? 2 : 4;
    Out grid;
    grid.put<uint32_t>(0x2 | 0x4);   // active-mask + Blosc
    grid.put<uint32_t>(1);           // metadata: one entry
    grid.str("class");
    grid.str("string");
    grid.str("fog volume");
    grid.str("ScaleTranslateMap");
    for (double v : {1.0, 2.0, 3.0, 0.1, 0.1, 0.1}) grid.put(v);
    for (int i = 0; i < 12; ++i) grid.put(0.0);
    grid.put<int32_t>(1);            // buffer count
    grid.put<float>(0.0f);           // background
    grid.put<uint32_t>(0);           // root tiles
    grid.put<uint32_t>(1);           // root children
    for (int a = 0; a < 3; ++a) grid.put<int32_t>(0);
    grid.mask(32768, {0});           // internal 5: child 0
    grid.mask(32768, {});            // no active tiles
    grid.put<int8_t>(0);             // NO_MASK_OR_INACTIVE_VALS, nothing active:
    if (!half) grid.put<int64_t>(0); // full floats frame even no values; half floats write nothing
    grid.mask(4096, {0, 256});       // internal 4: leaves (0,0,0) and (8,0,0)
    grid.mask(4096, {16});           // tile at (0,8,0)
    grid.put<int8_t>(0);
    blosc_values(grid, data({0.5f}), ts);
    grid.mask(512, {});              // leaf topologies
    grid.mask(512, {});
    // buffers
    std::vector<size_t> all(512), slab;
    for (size_t i = 0; i < 512; ++i) all[i] = i;
    for (size_t i = 0; i < 64; ++i) slab.push_back(i);   // x = 0
    grid.mask(512, all);
    grid.put<int8_t>(6);             // NO_MASK_AND_ALL_VALS
    std::vector<float> ramp(512);
    for (int i = 0; i < 512; ++i) ramp[i] = static_cast<float>(i >> 6) / 8.0f;
    blosc_values(grid, data(ramp), ts);
    grid.mask(512, slab);
    grid.put<int8_t>(0);
    blosc_values(grid, data(std::vector<float>(64, 1.0f)), ts);

    Out f;
    f.put<int64_t>(0x56444220);
    f.put<uint32_t>(224);
    f.put<uint32_t>(11);
    f.put<uint32_t>(0);
    f.put<uint8_t>(1);
    const std::string uuid = "00000000-0000-0000-0000-000000000000";
    f.b.insert(f.b.end(), uuid.begin(), uuid.end());
    f.put<uint32_t>(0);              // file metadata
    f.put<int32_t>(1);
    f.str("density");
    f.str(half ? "Tree_float_5_4_3_HalfFloat" : "Tree_float_5_4_3");
    f.str("");
    const int64_t start = static_cast<int64_t>(f.b.size()) + 24;
    f.put<int64_t>(start);
    f.put<int64_t>(start);
    f.put<int64_t>(start + static_cast<int64_t>(grid.b.size()));
    f.bytes(grid.b);
    const auto path = (std::filesystem::temp_directory_path() / "easy3d_test.vdb").string();
    std::ofstream(path, std::ios::binary).write(reinterpret_cast<const char*>(f.b.data()),
                                                static_cast<std::streamsize>(f.b.size()));
    return path;
}

}  // namespace

TEST_CASE("LZ4 blocks decode, overlapping matches included", "[vdb]") {
    const uint8_t src[] = {0x3B, 'a', 'b', 'c', 3, 0};   // "abc" then copy 15 bytes from 3 back
    uint8_t dst[18];
    REQUIRE(lz4_decompress_block(src, sizeof src, dst, sizeof dst) == 18);
    CHECK(std::string(reinterpret_cast<char*>(dst), 18) == "abcabcabcabcabcabc");
    const uint8_t bad[] = {0x3B, 'a', 'b', 'c', 9, 0};   // offset before the start
    CHECK_THROWS(lz4_decompress_block(bad, sizeof bad, dst, sizeof dst));
}

TEST_CASE("VDB: tiles, mask compression, Blosc framing, half floats", "[vdb]") {
    const bool half = GENERATE(true, false);
    const std::string path = write_test_vdb(half);
    auto grids = vdb_grids(path);
    REQUIRE(grids.size() == 1);
    CHECK(grids[0].name == "density");
    CHECK(grids[0].readable);

    VdbVolume v = read_vdb(path);
    CHECK(v.leaf_count == 2);
    CHECK(v.tile_count == 1);
    CHECK((v.nx == 16 && v.ny == 16 && v.nz == 8));
    CHECK(v.index_min == std::array<int, 3>{0, 0, 0});
    auto at = [&](int x, int y, int z) { return v.values[(static_cast<size_t>(z) * v.ny + y) * v.nx + x]; };
    CHECK(at(0, 0, 0) == 0.0f);
    CHECK(at(4, 3, 5) == Approx(0.5));      // ramp x / 8
    CHECK(at(7, 7, 7) == Approx(0.875));
    CHECK(at(8, 2, 3) == Approx(1.0));      // active slab of the second leaf
    CHECK(at(9, 2, 3) == 0.0f);             // inactive voxels: background
    CHECK(at(3, 12, 4) == Approx(0.5));     // the tile
    CHECK(at(12, 12, 4) == 0.0f);
    CHECK(v.max_value == Approx(1.0));
    CHECK(v.index_to_world[0] == Approx(0.1));
    CHECK(v.index_to_world[3] == Approx(1.0));
    CHECK(v.index_to_world[11] == Approx(3.0));

    // 2x downsampling averages 2^3 voxels per cell
    VdbVolume d = read_vdb(path, "density", 8);
    CHECK(d.step == 2);
    CHECK((d.nx == 8 && d.ny == 8 && d.nz == 4));
    auto dat = [&](int x, int y, int z) { return d.values[(static_cast<size_t>(z) * d.ny + y) * d.nx + x]; };
    CHECK(dat(0, 0, 0) == Approx(0.0625));  // x = 0, 1 -> (0 + 1/8) / 2
    CHECK(dat(4, 0, 0) == Approx(0.5));     // half the cell is the active slab
    CHECK(dat(1, 5, 1) == Approx(0.5));
    double sum = 0, dsum = 0;
    for (float x : v.values) sum += x;
    for (float x : d.values) dsum += x * 8;
    CHECK(dsum == Approx(sum));             // the total is kept

    CHECK_THROWS(read_vdb(path, "temperature"));
    std::remove(path.c_str());
}

TEST_CASE("VDB: OpenVDB sample files", "[vdb][assets]") {
    const std::filesystem::path dir = std::filesystem::path(EASY3D_SOURCE_DIR) / "assets" / "volumes" / "openvdb";
    if (!std::filesystem::exists(dir / "smoke.vdb")) SKIP("OpenVDB samples not downloaded (tools/fetch_vfx.py volumes)");
    for (const char* name : {"smoke.vdb", "fire.vdb", "explosion.vdb", "bunny_cloud.vdb", "smoke2.vdb"}) {
        const auto path = (dir / name).string();
        if (!std::filesystem::exists(path)) continue;
        VdbVolume v = read_vdb(path, "density", 128);
        INFO(name << ": " << v.nx << "x" << v.ny << "x" << v.nz << " step " << v.step << " leaves " << v.leaf_count
                  << " tiles " << v.tile_count << " max " << v.max_value);
        CHECK(v.leaf_count > 0);
        CHECK(v.max_value > 0.0f);
        CHECK(v.max_value < 1e4f);
        CHECK(std::max({v.nx, v.ny, v.nz}) <= 128);
        size_t nonzero = 0;
        for (float x : v.values) nonzero += x > 0.0f;
        CHECK(nonzero > v.values.size() / 100);
        WARN(name << ": " << v.nx << "x" << v.ny << "x" << v.nz << " step " << v.step << ", " << v.leaf_count
                  << " leaves, max " << v.max_value);
    }
    CHECK(vdb_grids((dir / "explosion.vdb").string()).size() == 3);
}
