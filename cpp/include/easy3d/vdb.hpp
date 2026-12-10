// OpenVDB files (.vdb): scalar float grids read into a dense, optionally downsampled block for
// GPU volume rendering. No OpenVDB dependency: the file format (versions 222+, the ones Houdini,
// Blender and EmberGen write) is parsed directly, with Blosc (LZ4) and uncompressed data.
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace easy3d {

struct VdbGridInfo {
    std::string name;   // e.g. "density", "temperature", "flame"
    std::string type;   // e.g. "Tree_float_5_4_3_HalfFloat"
    bool readable = false;   // a float grid this reader can load
};

struct VdbVolume {
    std::string name;
    int nx = 0, ny = 0, nz = 0;             // dense resolution (x fastest in `values`)
    std::array<int, 3> index_min{};         // index-space box the dense block covers: [min, max)
    std::array<int, 3> index_max{};
    int step = 1;                           // voxels per dense cell along each axis (box-filtered)
    std::array<double, 16> index_to_world{};   // row-major affine, column vectors
    float max_value = 0.0f;
    float background = 0.0f;
    size_t leaf_count = 0, tile_count = 0;
    std::vector<float> values;
};

std::vector<VdbGridInfo> vdb_grids(const std::string& path);

// Loads float grid `grid` (empty: the first float grid). The dense block is downsampled by an
// integer step so no axis exceeds `max_resolution`. Throws std::runtime_error on unsupported files.
VdbVolume read_vdb(const std::string& path, const std::string& grid = "", int max_resolution = 256);

// The same, resampled onto the box and step of `like` (another grid of the file, e.g. temperature on
// the density grid's block, so one box serves both on the GPU).
VdbVolume read_vdb_like(const std::string& path, const std::string& grid, const VdbVolume& like);

// Procedural volume (dust, smoke): puffs = x, y, z, radius, density per puff, each a soft ball
// (density at its middle, smoothly 0 at its radius), multiplied by fractal value noise of feature
// size `noise_scale` metres (noise 0 = smooth balls, 1 = billowy), in a dense block of `voxel`-metre
// voxels around them (coarser if an axis would exceed max_resolution). index_to_world maps voxels
// (index_min = 0) to world space.
VdbVolume splat_puffs(const std::vector<double>& puffs, double voxel, double noise = 0.5, uint32_t seed = 0,
                      int max_resolution = 96, double noise_scale = 0.05);

// Writes dense blocks (read_vdb's form: index_min, step, an axis-aligned index_to_world) as sparse
// float grids in one .vdb file (OpenVDB format 224, active values only, uncompressed) that OpenVDB,
// Blender and Houdini read. Voxels at or below `threshold` are left out.
void write_vdb(const std::string& path, const std::vector<VdbVolume>& grids, float threshold = 1e-4f);

// Exposed for tests.
std::vector<uint8_t> blosc_decompress(const uint8_t* src, size_t size);
size_t lz4_decompress_block(const uint8_t* src, size_t src_size, uint8_t* dst, size_t dst_size);
// zlib stream (RFC 1950 header + deflate, RFC 1951; Adler-32 checked), as OpenVDB's ZIP compression
// writes it. `expected` (when > 0) is the decoded size, which is also the output limit.
std::vector<uint8_t> zlib_decompress(const uint8_t* src, size_t size, size_t expected = 0);

}  // namespace easy3d
