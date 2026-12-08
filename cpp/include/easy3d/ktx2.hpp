#pragma once
// KTX2 textures (Basis Universal ETC1S / UASTC, optionally Zstd-supercompressed), as written by
// gltfpack -tc into the asset library's .glb files. Decoded with the vendored Basis Universal
// transcoder to plain RGBA8 so the path tracer and Qt can use them.
#include <cstdint>
#include <vector>

namespace easy3d {

struct Ktx2Image {
    int width = 0;
    int height = 0;
    bool srgb = false;              // the file says its colours are sRGB-encoded
    std::vector<uint8_t> rgba;      // top row first
};

// Throws std::runtime_error on data it cannot decode. Only the top mip level is decoded.
Ktx2Image decode_ktx2(const uint8_t* data, size_t size);

}  // namespace easy3d
