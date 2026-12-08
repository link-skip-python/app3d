// Radiance .hdr (RGBE) images: the format of the HDRI library (assets/hdris, Poly Haven 2k).
#pragma once

#include <string>
#include <vector>

namespace easy3d {

struct HdrImage {
    int width = 0, height = 0;
    std::vector<float> rgb;   // linear, width*height*3, top row first
};

// Throws std::runtime_error on unreadable / malformed files. Supports flat and RLE scanlines and
// the standard "-Y h +X w" orientation (every other orientation is rejected).
HdrImage load_hdr(const std::string& path);
HdrImage decode_hdr(const std::vector<unsigned char>& bytes);

// Importance-sampling tables for an equirectangular environment (Z up, Blender's mapping).
//   marginal:    height + 1 values, CDF over rows
//   conditional: height * (width + 1) values, CDF over columns per row
//   pdf:         width * height values, density in (u, v) space (integrates to 1)
//   integral:    sum of the sampling weights (luminance * sin(theta), with a small floor)
struct EnvSampling {
    std::vector<float> marginal, conditional, pdf;
    double integral = 0.0;
};
EnvSampling build_env_sampling(int width, int height, const std::vector<float>& rgb);

}  // namespace easy3d
