// OpenVDB reader: a hand-written file (tiles, mask compression, Blosc framing, half floats,
// downsampling) everywhere; the sample files from tools/fetch_vfx.py when they are downloaded.
#include <catch_amalgamated.hpp>

#include <algorithm>
#include <cmath>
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

// The same values framed for ZIP compression: int64 size, then a zlib stream of stored (level 0)
// deflate blocks, split so that more than one block is read.
uint32_t adler32(const std::vector<uint8_t>& v) {
    uint32_t a = 1, b = 0;
    for (uint8_t c : v) {
        a = (a + c) % 65521;
        b = (b + a) % 65521;
    }
    return (b << 16) | a;
}

void zip_values(Out& o, const std::vector<uint8_t>& raw, uint8_t) {
    Out z;
    z.put<uint8_t>(0x78);
    z.put<uint8_t>(0x01);
    const size_t chunk = 300;
    for (size_t at = 0; at < raw.size() || at == 0; at += chunk) {
        const size_t n = std::min(chunk, raw.size() - at);
        z.put<uint8_t>(at + chunk >= raw.size() ? 1 : 0);
        z.put<uint16_t>(static_cast<uint16_t>(n));
        z.put<uint16_t>(static_cast<uint16_t>(~n));
        z.b.insert(z.b.end(), raw.begin() + static_cast<long>(at), raw.begin() + static_cast<long>(at + n));
        if (raw.empty()) break;
    }
    const uint32_t ad = adler32(raw);
    for (int k = 3; k >= 0; --k) z.put<uint8_t>(static_cast<uint8_t>(ad >> (8 * k)));
    o.put<int64_t>(static_cast<int64_t>(z.b.size()));
    o.bytes(z.b);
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
std::string write_test_vdb(bool half, bool zip = false) {
    auto frame = zip ? zip_values : blosc_values;
    auto data = [&](const std::vector<float>& v) {
        if (half) return half_bytes(v);
        std::vector<uint8_t> r(v.size() * 4);
        std::memcpy(r.data(), v.data(), r.size());
        return r;
    };
    const uint8_t ts = half ? 2 : 4;
    Out grid;
    grid.put<uint32_t>(zip ? (0x2 | 0x1) : (0x2 | 0x4));   // active-mask + Blosc or ZIP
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
    frame(grid, data({0.5f}), ts);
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
    frame(grid, data(ramp), ts);
    grid.mask(512, slab);
    grid.put<int8_t>(0);
    frame(grid, data(std::vector<float>(64, 1.0f)), ts);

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

TEST_CASE("zlib streams decode: fixed and dynamic Huffman, checksum, limits", "[vdb]") {
    // made with Python's zlib.compress(..., 9)
    const uint8_t fixed_z[] = {0x78, 0xDA, 0x4B, 0x4C, 0x4A, 0x4E, 0x44, 0x45, 0x0A, 0x19, 0xA9, 0x39, 0x39, 0xF9, 0xC8, 0x24, 0x00, 0xF9, 0xF3, 0x0D, 0x81};
    const uint8_t dyn_z[] = {0x78, 0xDA, 0x85, 0x55, 0xD9, 0x4E, 0xC4, 0x30, 0x0C, 0xFC, 0x95, 0xFE, 0x1A, 0xD2, 0x66, 0x51, 0x45, 0x96, 0x4A, 0x7B, 0x09, 0xFE, 0x1E, 0xAD, 0x93, 0x76, 0x0E, 0x1B, 0x78, 0x49, 0x5B, 0x5F, 0x19, 0xDB, 0x63, 0xB7, 0xB7, 0xB7, 0xF3, 0x72, 0xBB, 0x6C, 0x1F, 0x6D, 0xB9, 0xAF, 0xBD, 0x2D, 0xCF, 0xAD, 0x3F, 0x2E, 0x6D, 0x39, 0xB5, 0xCF, 0xDB, 0x7A, 0xFF, 0x3E, 0x9E, 0xFD, 0x65, 0x36, 0x75, 0xE7, 0xF5, 0x9A, 0xEC, 0xC2, 0x37, 0x8E, 0x5D, 0x12, 0x56, 0xA2, 0x36, 0x17, 0x0E, 0xC3, 0x7A, 0x96, 0x0F, 0x60, 0xCF, 0xED, 0xAB, 0xF5, 0x61, 0x33, 0x04, 0x7B, 0x88, 0xA1, 0x50, 0x59, 0xB8, 0x07, 0x5C, 0xCF, 0x81, 0xE3, 0xBF, 0x5F, 0xD7, 0xD3, 0x88, 0x18, 0xA6, 0xF1, 0x19, 0xC7, 0x4C, 0xF4, 0x15, 0x37, 0x0C, 0x47, 0x70, 0x49, 0x66, 0x68, 0x61, 0x1D, 0x6F, 0x43, 0xE8, 0x57, 0x12, 0xE6, 0x8E, 0x42, 0xE3, 0x72, 0x2B, 0x49, 0xD8, 0xE0, 0x00, 0xAA, 0x9C, 0xCA, 0x01, 0xC1, 0xB2, 0x23, 0x0D, 0x95, 0x8D, 0xDB, 0x07, 0xE0, 0x5A, 0xB8, 0xE9, 0xC3, 0x3D, 0x40, 0x75, 0x43, 0x80, 0x26, 0xCB, 0xCD, 0x39, 0x29, 0xF8, 0x91, 0x00, 0x40, 0xE2, 0x8D, 0xAA, 0xAB, 0x81, 0xE8, 0x42, 0xA6, 0x42, 0xC4, 0x67, 0x3E, 0xEC, 0x27, 0x11, 0x05, 0x57, 0x50, 0x7E, 0xEC, 0x8F, 0x0C, 0x32, 0x61, 0x53, 0x57, 0xA4, 0xE9, 0x60, 0x8D, 0x62, 0xE6, 0xCA, 0x5A, 0x2B, 0xFE, 0x37, 0x44, 0x55, 0x39, 0x31, 0x23, 0x80, 0xF7, 0x1E, 0xAC, 0xC0, 0xA1, 0xEC, 0x2B, 0x2F, 0x3E, 0x68, 0x21, 0x55, 0xC1, 0xB4, 0x88, 0x58, 0xE3, 0x11, 0x2C, 0xE2, 0x32, 0x5C, 0xD1, 0x2B, 0x24, 0x84, 0x4F, 0x1E, 0xAB, 0x19, 0xBC, 0x66, 0x2A, 0x02, 0xC2, 0x45, 0x06, 0xF9, 0x97, 0x86, 0x18, 0x10, 0xE6, 0x31, 0x02, 0x95, 0x93, 0xE9, 0x4D, 0x05, 0x7F, 0xC4, 0x0C, 0xCC, 0xA8, 0x98, 0x2A, 0x85, 0xA3, 0x59, 0xA0, 0x57, 0x2A, 0x9D, 0x95, 0x59, 0xE8, 0x40, 0x20, 0x12, 0xFD, 0xA9, 0x44, 0x5E, 0xAD, 0xB4, 0x1E, 0xA7, 0x0B, 0x4A, 0x49, 0xBA, 0x3C, 0x13, 0x05, 0x7E, 0x3E, 0xAB, 0x25, 0x93, 0xC9, 0xC9, 0x74, 0x22, 0x90, 0x96, 0x20, 0xB7, 0x46, 0x64, 0xE8, 0x1E, 0xB1, 0x02, 0xCD, 0xA5, 0x8C, 0xBD, 0x5B, 0xB9, 0x51, 0x99, 0x32, 0xF9, 0xBF, 0x54, 0xCD, 0x8B, 0x4C, 0x01, 0x36, 0x18, 0x50, 0xE4, 0xAB, 0x68, 0x55, 0x11, 0xA4, 0x6A, 0xD1, 0x65, 0x32, 0xF3, 0x44, 0xD8, 0xB6, 0xE7, 0x9F, 0x22, 0x75, 0xD8, 0x29, 0x2C, 0xA0, 0x74, 0x56, 0x8B, 0xDD, 0xF8, 0xD7, 0x56, 0x76, 0xAA, 0x7A, 0x30, 0x5F, 0xB1, 0xA5, 0x5E, 0x85, 0x25, 0x48, 0x55, 0x71, 0xAE, 0x28, 0x17, 0xE3, 0xAC, 0x16, 0xB1, 0xFE, 0x02, 0x08, 0x99, 0xD0, 0xCE, 0x86, 0x25, 0xFD, 0x3C, 0x74, 0x1F, 0x51, 0x2C, 0x7D, 0xD8, 0x92, 0x11, 0xCA, 0x1F, 0x34, 0xF8, 0x01, 0x88, 0x56, 0x72, 0xA8};
    auto a = zlib_decompress(fixed_z, sizeof fixed_z);
    CHECK(std::string(a.begin(), a.end()) == "abcabcabcabcabcabc hello hello hello");
    auto b = zlib_decompress(dyn_z, sizeof dyn_z, 2371);
    REQUIRE(b.size() == 2371);
    size_t sum = 0;
    for (uint8_t c : b) sum += c;
    CHECK(sum == 225914);
    CHECK_THROWS(zlib_decompress(dyn_z, sizeof dyn_z, 100));          // larger than the limit
    std::vector<uint8_t> bad(dyn_z, dyn_z + sizeof dyn_z);
    bad[bad.size() - 1] ^= 0x55;                                     // checksum
    CHECK_THROWS(zlib_decompress(bad.data(), bad.size()));
    CHECK_THROWS(zlib_decompress(fixed_z, 8));                       // truncated
}

TEST_CASE("VDB: tiles, mask compression, Blosc / ZIP framing, half floats", "[vdb]") {
    const bool half = GENERATE(true, false);
    const bool zip = GENERATE(false, true);
    const std::string path = write_test_vdb(half, zip);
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

TEST_CASE("Splatted puffs: soft balls in world space, noise, the resolution cap", "[vdb]") {
    // two puffs 0.5 m apart, radius 0.2, 5 cm voxels
    const std::vector<double> puffs = {0.0, 0.0, 1.0, 0.2, 10.0, 0.5, 0.0, 1.0, 0.2, 10.0};
    VdbVolume v = splat_puffs(puffs, 0.05, 0.0);
    REQUIRE(v.values.size() == size_t(v.nx) * v.ny * v.nz);
    const auto& m = v.index_to_world;
    auto at = [&](double x, double y, double z) {   // nearest voxel to a world point
        const int i = int(std::lround((x - m[3]) / m[0])), j = int(std::lround((y - m[7]) / m[5])),
                  k = int(std::lround((z - m[11]) / m[10]));
        REQUIRE((i >= 0 && i < v.nx && j >= 0 && j < v.ny && k >= 0 && k < v.nz));
        return v.values[(size_t(k) * v.ny + j) * v.nx + i];
    };
    CHECK(m[0] == Approx(0.05));
    CHECK(v.nx > v.ny);                                  // longer along x
    CHECK(at(0.0, 0.0, 1.0) == Approx(10.0f).epsilon(0.05));
    CHECK(at(0.5, 0.0, 1.0) == Approx(10.0f).epsilon(0.05));
    CHECK(at(0.25, 0.0, 1.0) == 0.0f);                    // the gap between them is clear
    CHECK(at(0.1, 0.0, 1.0) < at(0.05, 0.0, 1.0));        // falls off from the middle
    CHECK(v.max_value == Approx(10.0f).epsilon(0.05));

    VdbVolume n = splat_puffs(puffs, 0.05, 1.0, 7);       // noise changes values, not the block
    CHECK(n.nx == v.nx);
    CHECK(n.values != v.values);
    CHECK(splat_puffs(puffs, 0.05, 1.0, 7).values == n.values);   // and is repeatable

    VdbVolume c = splat_puffs({0, 0, 0, 5.0, 1.0}, 0.01, 0.0, 0, 32);   // 10 m across at 1 cm: capped
    CHECK(std::max({c.nx, c.ny, c.nz}) <= 32);
    CHECK(c.max_value > 0.5f);

    // a puff far smaller than the voxels still lands in some, with its mass kept
    VdbVolume s = splat_puffs({0, 0, 0, 0.1, 1.0, 3.0, 0, 0, 0.002, 1000.0}, 0.05, 0.0);
    double mass = 0.0;
    for (float x : s.values) mass += x;
    const double big = 0.1 * 0.1 * 0.1 * 4.0 / 3.0 * 3.14159265 * 1.0 * 8.0 / 35.0;   // the large one's
    CHECK(mass * 0.05 * 0.05 * 0.05 > big);
}

TEST_CASE("VDB: written grids read back (sparse leaves, several grids, the transform)", "[vdb]") {
    VdbVolume a;
    a.name = "density";
    a.nx = 40;
    a.ny = 30;
    a.nz = 20;
    a.index_to_world = {0.05, 0, 0, 1.0, 0, 0.05, 0, -2.0, 0, 0, 0.05, 0.5, 0, 0, 0, 1};
    a.values.assign(size_t(a.nx) * a.ny * a.nz, 0.f);
    for (int k = 0; k < a.nz; ++k)
        for (int j = 0; j < a.ny; ++j)
            for (int i = 0; i < a.nx; ++i) {
                const double d = std::sqrt((i - 20.0) * (i - 20.0) + (j - 15.0) * (j - 15.0) + (k - 10.0) * (k - 10.0));
                a.values[(size_t(k) * a.ny + j) * a.nx + i] = d < 9 ? static_cast<float>(1.0 - d / 9) : 0.f;
            }
    VdbVolume b = a;
    b.name = "flame";
    for (float& x : b.values) x *= 2.f;
    const std::string path = (std::filesystem::temp_directory_path() / "easy3d_write_test.vdb").string();
    write_vdb(path, {a, b}, 1e-6f);
    const auto grids = vdb_grids(path);
    REQUIRE(grids.size() == 2);
    CHECK(grids[0].name == "density");
    CHECK(grids[1].name == "flame");
    CHECK(grids[1].readable);
    const VdbVolume r = read_vdb(path, "density", 256);
    // the box is the active voxels' leaves (8-aligned), the transform comes back
    CHECK(r.index_to_world[0] == Approx(0.05));
    CHECK(r.index_to_world[3] == Approx(1.0));
    CHECK(r.index_to_world[7] == Approx(-2.0));
    CHECK(r.index_to_world[11] == Approx(0.5));
    CHECK(r.max_value == Approx(1.0f).margin(0.02));
    double sa = 0, sr = 0;
    for (float x : a.values) sa += x;
    for (float x : r.values) sr += x;
    CHECK(sr == Approx(sa).epsilon(1e-5));
    // voxel by voxel, where both cover it
    int checked = 0;
    for (int k = r.index_min[2]; k < r.index_max[2]; ++k)
        for (int j = r.index_min[1]; j < r.index_max[1]; ++j)
            for (int i = r.index_min[0]; i < r.index_max[0]; ++i) {
                if (i < 0 || j < 0 || k < 0 || i >= a.nx || j >= a.ny || k >= a.nz) continue;
                const float want = a.values[(size_t(k) * a.ny + j) * a.nx + i];
                const float got = r.values[(size_t(k - r.index_min[2]) * r.ny + (j - r.index_min[1])) * r.nx + (i - r.index_min[0])];
                if (std::abs(want - got) > 1e-6f) FAIL("voxel " << i << "," << j << "," << k << ": " << got << " != " << want);
                ++checked;
            }
    CHECK(checked > 1000);
    const VdbVolume f = read_vdb_like(path, "flame", r);
    CHECK(f.max_value == Approx(2.0f).margin(0.04));
    std::filesystem::remove(path);
}
